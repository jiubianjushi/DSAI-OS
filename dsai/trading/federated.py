#!/usr/bin/env python3
"""
DSAI-OS 交易期 — 隐私计算（联邦学习，横向 FedAvg 先行）

决策 #6.3（已拍板）：隐私计算纳入交易期目标，**联邦学习（横向）先行**、
SMPC 中置、同态加密后置。联邦学习适合「联合建模」场景（数据使用权交易）。

核心不变式：**数据不出本地**——各参与方只上传「模型参数 / 梯度」，不上传
原始数据；聚合服务器只见参数聚合结果，不见任何一行原始数据。

本模块用纯 NumPy 落地最小可跑闭环（横向 FedAvg），演示与验证该不变式：
    - ``FedClient`` 持有本地数据（X/y），``local_update`` 只产出模型权重
      更新（不含数据）。
    - ``FedServer`` 用 FedAvg（按样本数加权平均）聚合各 client 更新，
      可选叠加差分隐私噪声（Laplace 机制）。

用法：
    server = FedServer(model=LinearModel(dim=3))
    client_a = FedClient(X_a, y_a)
    client_b = FedClient(X_b, y_b)
    updates = [client_a.local_update(), client_b.local_update()]
    global_model = server.aggregate(updates)          # FedAvg 聚合
    # 可选差分隐私：server.aggregate(updates, dp_epsilon=0.5)
"""

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import numpy as np


class LinearModel:
    """简单线性回归模型（NumPy），用于联邦学习本地训练与聚合演示。"""

    def __init__(self, dim: int, rng: Optional[np.random.Generator] = None):
        if dim < 1:
            raise ValueError("dim 须 >= 1")
        self.weights = np.zeros(dim, dtype=np.float64)
        self.bias = 0.0
        self._rng = rng or np.random.default_rng(0)

    def predict(self, X: np.ndarray) -> np.ndarray:
        return X @ self.weights + self.bias

    def loss(self, X: np.ndarray, y: np.ndarray) -> float:
        """均方误差（MSE）。"""
        err = self.predict(X) - y
        return float(np.mean(err ** 2))

    def grad(self, X: np.ndarray, y: np.ndarray) -> tuple:
        """MSE 梯度 ``(dw, db)``。"""
        err = self.predict(X) - y
        n = X.shape[0]
        dw = (X.T @ err) / n
        db = float(np.mean(err))
        return dw, db

    def apply_grad(self, dw: np.ndarray, db: float, lr: float = 0.1) -> None:
        self.weights = self.weights - lr * dw
        self.bias = self.bias - lr * db

    def set_weights(self, weights: np.ndarray, bias: float) -> None:
        self.weights = np.asarray(weights, dtype=np.float64)
        self.bias = float(bias)

    def snapshot(self) -> Dict[str, Any]:
        return {"weights": self.weights.copy(), "bias": self.bias}


class FedClient:
    """本地参与方：持有本地数据，**只产出模型更新，不上传原始数据**。

    Args:
        X: 本地特征矩阵（n_samples × n_features）。
        y: 本地标签（n_samples,）。
        model: 本地模型（可选，默认零初始化）。
    """

    def __init__(self, X: np.ndarray, y: np.ndarray,
                 model: Optional[LinearModel] = None):
        self.X = np.asarray(X, dtype=np.float64)
        self.y = np.asarray(y, dtype=np.float64)
        if self.X.ndim != 2 or self.y.shape[0] != self.X.shape[0]:
            raise ValueError("X 须为二维，且样本数与 y 一致")
        if self.X.shape[0] < 1:
            raise ValueError("样本数须 >= 1（空数据无法参与联邦学习）")
        if self.X.shape[1] < 1:
            raise ValueError("特征维度须 >= 1")
        self.model = model or LinearModel(self.X.shape[1])
        self.n = self.X.shape[0]

    def local_update(self, lr: float = 0.1, steps: int = 1) -> Dict[str, Any]:
        """本地训练 ``steps`` 步，返回模型更新（**不含原始数据**）。

        返回 ``{weights, bias, n}``——仅模型参数与样本数，数据 X/y 永不外传。
        """
        if steps < 0:
            raise ValueError("steps 须 >= 0")
        for _ in range(steps):
            dw, db = self.model.grad(self.X, self.y)
            self.model.apply_grad(dw, db, lr)
        return {
            "weights": self.model.weights.copy(),
            "bias": self.model.bias,
            "n": self.n,
        }


class FedServer:
    """聚合服务器：FedAvg 加权平均，**只收模型更新，不见数据**。

    Args:
        model: 全局模型（可选）。
    """

    def __init__(self, model: Optional[LinearModel] = None):
        self.global_model = model

    @staticmethod
    def fedavg(updates: List[Dict[str, Any]]) -> Dict[str, Any]:
        """按样本数加权的 FedAvg 聚合（不含差分隐私）。

        校验：更新非空、逐条含 weights/bias/n、样本数 > 0、权重为一致形状的
        一维向量（避免不同 client 维度不一致时产生难以理解的广播错误）。
        """
        if not updates:
            raise ValueError("无可聚合的更新")
        dim = None
        for i, u in enumerate(updates):
            if "weights" not in u or "bias" not in u or "n" not in u:
                raise ValueError(f"第 {i} 个更新缺少 weights/bias/n 字段")
            w = np.asarray(u["weights"], dtype=np.float64)
            if w.ndim != 1:
                raise ValueError(f"第 {i} 个更新的 weights 须为一维向量")
            if dim is None:
                dim = w.shape[0]
            elif w.shape[0] != dim:
                raise ValueError(
                    f"第 {i} 个更新的权重维度 {w.shape[0]} 与首个 {dim} 不一致"
                )
            if not isinstance(u["n"], (int, float)) or isinstance(u["n"], bool) or u["n"] <= 0:
                raise ValueError(f"第 {i} 个更新的样本数 n 须为正数")
        total_n = sum(u["n"] for u in updates)
        weights = sum(
            np.asarray(u["weights"], dtype=np.float64) * u["n"]
            for u in updates
        ) / total_n
        bias = sum(u["bias"] * u["n"] for u in updates) / total_n
        return {"weights": weights, "bias": float(bias), "n": total_n}

    def aggregate(self, updates: List[Dict[str, Any]],
                  dp_epsilon: Optional[float] = None,
                  rng: Optional[np.random.Generator] = None) -> Dict[str, Any]:
        """FedAvg 聚合，可选叠加差分隐私噪声（Laplace 机制）。

        Args:
            updates: 各 client 的 ``local_update`` 返回值。
            dp_epsilon: 隐私预算 ε（>0 时对聚合权重加 Laplace 噪声；
                权重裁剪敏感度简化为 1/total_n，噪声 scale = 1/(ε·total_n)）。
            rng: 噪声随机源（可选，注入以复现；默认新建）。

        Returns:
            ``{weights, bias, n}`` 全局模型参数。
        """
        result = self.fedavg(updates)
        if dp_epsilon is not None:
            if dp_epsilon <= 0:
                raise ValueError("dp_epsilon 须 > 0")
            scale = 1.0 / (dp_epsilon * result["n"])
            rng = rng or np.random.default_rng()
            result["weights"] = result["weights"] + rng.laplace(
                0.0, scale, size=result["weights"].shape
            )
            result["bias"] = result["bias"] + float(rng.laplace(0.0, scale))
        if self.global_model is not None:
            self.global_model.set_weights(result["weights"], result["bias"])
        return result

    def run_round(self, clients: List[FedClient], *, local_steps: int = 1,
                  lr: float = 0.1,
                  dp_epsilon: Optional[float] = None,
                  rng: Optional[np.random.Generator] = None) -> Dict[str, Any]:
        """执行一轮联邦学习：各 client 本地更新 → 服务器聚合 → 返回全局模型。"""
        updates = [c.local_update(lr=lr, steps=local_steps) for c in clients]
        return self.aggregate(updates, dp_epsilon=dp_epsilon, rng=rng)
