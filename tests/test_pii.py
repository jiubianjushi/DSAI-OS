"""DSAI-OS 成长期 — 中文敏感信息检测与脱敏测试"""

from dsai.ai.classifier import SeedClassifier


AI = SeedClassifier()


def test_valid_cn_id_detected():
    """合法身份证号（含正确校验位）被检测"""
    # 11010519491231002X 是合法示例（校验位 X）
    text = "身份证号 11010519491231002X 属于用户"
    findings = AI.detect_sensitive(text)
    types = [f["type"] for f in findings]
    assert "CHINA_ID" in types


def test_invalid_cn_id_not_detected():
    """校验位错误的身份证号不被误报"""
    text = "身份证号 110105194912310021 无效"
    findings = AI.detect_sensitive(text)
    types = [f["type"] for f in findings]
    assert "CHINA_ID" not in types


def test_mobile_detected():
    """手机号（1[3-9] 开头 11 位）被检测"""
    text = "联系方式 13812345678"
    findings = AI.detect_sensitive(text)
    assert any(f["type"] == "MOBILE" for f in findings)


def test_mobile_invalid_prefix_not_detected():
    """非 1[3-9] 开头（如 120...）不被误报为手机号"""
    text = "号码 12012345678"
    findings = AI.detect_sensitive(text)
    assert not any(f["type"] == "MOBILE" for f in findings)


def test_bank_card_luhn_detected():
    """通过 Luhn 校验的银行卡号被检测"""
    text = "卡号 6222020200112233446"
    findings = AI.detect_sensitive(text)
    assert any(f["type"] == "BANK_CARD" for f in findings)


def test_bank_card_invalid_luhn_not_detected():
    """Luhn 校验失败的纯数字串不被误报为银行卡"""
    text = "卡号 6222020200112233445"  # 改末位使 Luhn 失败
    findings = AI.detect_sensitive(text)
    assert not any(f["type"] == "BANK_CARD" for f in findings)


def test_uscc_detected():
    """统一社会信用代码被检测"""
    # 91350100M000100Y43 是合法示例
    text = "企业信用代码 91350100M000100Y43"
    findings = AI.detect_sensitive(text)
    assert any(f["type"] == "USCC" for f in findings)


def test_email_detected():
    """邮箱被检测"""
    text = "联系 test@example.com"
    findings = AI.detect_sensitive(text)
    assert any(f["type"] == "EMAIL" for f in findings)


def test_mask_id_preserves_head_tail():
    """身份证脱敏保留前 4 后 4"""
    token = "11010519491231002X"
    masked = AI._mask_token(token, "CHINA_ID")
    assert masked.startswith("1101")
    assert masked.endswith("002X")
    assert len(masked) == len(token)


def test_mask_mobile():
    """手机号脱敏保留前 3 后 4"""
    masked = AI._mask_token("13812345678", "MOBILE")
    assert masked == "138****5678"


def test_mask_email():
    """邮箱脱敏保留首字符与域名"""
    masked = AI._mask_token("alice@example.com", "EMAIL")
    assert masked == "a****@example.com"


def test_mask_sensitive_inline():
    """整段文本脱敏后不再含明文 PII"""
    text = "姓名张三，手机 13812345678，邮箱 alice@example.com"
    masked = AI.mask_sensitive(text)
    assert "13812345678" not in masked
    assert "alice" not in masked
    assert "138****5678" in masked


def test_mask_no_findings_returns_original():
    """无敏感信息时原样返回"""
    text = "今天天气不错"
    assert AI.mask_sensitive(text) == text


def test_pii_adjacent_to_chinese_detected():
    """紧跟中文的 PII 也能检出（'身份证110...' 无空格分隔）"""
    text = "身份证11010519491231002X 卡6222020200112233446"
    findings = AI.detect_sensitive(text)
    types = {f["type"] for f in findings}
    assert "CHINA_ID" in types
    assert "BANK_CARD" in types
