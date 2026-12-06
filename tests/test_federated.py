"""DSAI-OS 交易期 M2 — 隐私计算（横向联邦学习）测试

覆盖：线性模型、FedAvg 加权聚合、差分隐私加噪，
以及「数据不出本地」核心不变量——client 只上传权重/样本数，不上传原始数据。
"""

import numpy as np
import pytest

from dsai.trading.federated import LinearModel, FedClient, FedServer


def _data(seed=0, n=50, noise=0.1):
    rng = np.random.default_rng(seed)
    true_w = np.array([2.0, -1.0, 0.5])
    X = rng.normal(size=(n, 3))
    y = X @ true_w + noise * rng.normal(size=n)
    return X, y, true_w


# ----------------------------------------------------------------------
# 线性模型
# ----------------------------------------------------------------------
class TestLinearModel:
    def test_predict_and_loss(self):
        m = LinearModel(3)
        X = np.ones((4, 3))
        y = np.zeros(4)
        assert m.loss(X, y) == 0.0  # 零模型对全 1 特征预测 0
        m.set_weights(np.array([1.0, 2.0, 3.0]), 0.5)
        assert np.allclose(m.predict(X), 6.5)

    def test_grad_reduces_loss(self):
        m = LinearModel(3)
        X, y, _ = _data()
        before = m.loss(X, y)
        dw, db = m.grad(X, y)
        m.apply_grad(dw, db, lr=0.1)
        assert m.loss(X, y) < before


# ----------------------------------------------------------------------
# 本地参与方（数据不出本地）
# ----------------------------------------------------------------------
class TestFedClient:
    def test_local_update_no_raw_data(self):
        """核心不变量：local_update 只上传权重/样本数，不上传原始数据。"""
        X, y, _ = _data()
        c = FedClient(X, y)
        u = c.local_update(steps=3)
        assert set(u.keys()) == {"weights", "bias", "n"}
        assert u["n"] == 50
        for forbidden in ("X", "y", "data", "features", "labels", "raw"):
            assert forbidden not in u

    def test_local_update_improves_local(self):
        X, y, _ = _data()
        c = FedClient(X, y)
        before = c.model.loss(X, y)
        c.local_update(steps=10, lr=0.1)
        assert c.model.loss(X, y) < before


# ----------------------------------------------------------------------
# 聚合服务器
# ----------------------------------------------------------------------
class TestFedServer:
    def test_fedavg_weighted_average(self):
        u1 = {"weights": np.array([1.0, 2.0]), "bias": 0.0, "n": 30}
        u2 = {"weights": np.array([3.0, 4.0]), "bias": 1.0, "n": 70}
        r = FedServer.fedavg([u1, u2])
        assert r["n"] == 100
        assert np.allclose(r["weights"], [2.4, 3.4])
        assert r["bias"] == 0.7

    def test_fedavg_empty_raises(self):
        with pytest.raises(ValueError):
            FedServer.fedavg([])

    def test_fedavg_shape_mismatch_raises(self):
        u1 = {"weights": np.zeros(2), "bias": 0.0, "n": 10}
        u2 = {"weights": np.zeros(3), "bias": 0.0, "n": 10}
        with pytest.raises(ValueError, match="维度"):
            FedServer.fedavg([u1, u2])

    def test_fedavg_missing_field_raises(self):
        with pytest.raises(ValueError, match="缺少"):
            FedServer.fedavg([{"weights": np.zeros(2), "bias": 0.0}])

    def test_fedavg_nonpositive_n_raises(self):
        with pytest.raises(ValueError, match="样本数"):
            FedServer.fedavg([{"weights": np.zeros(2), "bias": 0.0, "n": 0}])

    def test_aggregate_dp_noise(self):
        """差分隐私加噪后权重与明文聚合有差异（噪声非零）。"""
        Xa, ya, _ = _data(0)
        Xb, yb, _ = _data(1)
        updates = [FedClient(Xa, ya).local_update(),
                   FedClient(Xb, yb).local_update()]
        server = FedServer()
        plain = server.aggregate(updates)
        noisy = server.aggregate(updates, dp_epsilon=0.1)
        assert not np.allclose(plain["weights"], noisy["weights"])

    def test_aggregate_dp_epsilon_invalid(self):
        with pytest.raises(ValueError):
            FedServer().aggregate(
                [{"weights": np.zeros(2), "bias": 0.0, "n": 10}], dp_epsilon=0
            )

    def test_aggregate_dp_reproducible_with_rng(self):
        """注入同一随机源，差分隐私加噪结果可复现。"""
        u = [{"weights": np.zeros(3), "bias": 0.0, "n": 50}]
        r1 = FedServer().aggregate(u, dp_epsilon=0.5, rng=np.random.default_rng(7))
        r2 = FedServer().aggregate(u, dp_epsilon=0.5, rng=np.random.default_rng(7))
        assert np.allclose(r1["weights"], r2["weights"])
        assert r1["bias"] == r2["bias"]


# ----------------------------------------------------------------------
# 边界校验加固
# ----------------------------------------------------------------------
class TestValidation:
    def test_empty_data_raises(self):
        with pytest.raises(ValueError, match="样本数"):
            FedClient(np.zeros((0, 3)), np.zeros(0))

    def test_dim_zero_raises(self):
        with pytest.raises(ValueError, match="dim"):
            LinearModel(0)

    def test_negative_steps_raises(self):
        X, y, _ = _data()
        c = FedClient(X, y)
        with pytest.raises(ValueError, match="steps"):
            c.local_update(steps=-1)


# ----------------------------------------------------------------------
# 端到端：联邦学习一轮
# ----------------------------------------------------------------------
class TestFederatedEndToEnd:
    def test_round_reduces_global_loss(self):
        """聚合后全局模型损失显著下降，且数据从未离开本地。"""
        Xa, ya, _ = _data(0)
        Xb, yb, _ = _data(1)
        ca = FedClient(Xa, ya)
        cb = FedClient(Xb, yb)
        init = LinearModel(3)
        before = (init.loss(Xa, ya) + init.loss(Xb, yb)) / 2

        server = FedServer()
        res = None
        for _ in range(5):
            res = server.run_round([ca, cb], local_steps=5, lr=0.1)

        m = LinearModel(3)
        m.set_weights(res["weights"], res["bias"])
        after = (m.loss(Xa, ya) + m.loss(Xb, yb)) / 2
        assert after < before
