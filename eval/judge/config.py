"""Judge identity shared by offline validation and the optional live adapter."""
import os

JUDGE_MODEL = os.getenv("HM_JUDGE_MODEL", "gemini-3.5-flash-lite")
