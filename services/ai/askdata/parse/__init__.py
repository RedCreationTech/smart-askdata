"""多模态/半结构化文本解析 (指标 2): 格式识别 → 内置解析 或 LLM 生成代码 → 沙箱执行 → 落库。"""
from askdata.parse import author, builtin, detect, files, sandbox

__all__ = ["author", "builtin", "detect", "files", "sandbox"]
