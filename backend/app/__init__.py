"""盐AI 后端包。

`.env` 必须在任何子模块被导入前就注入进程环境：厂商 Key 由
`app.llm.client.api_key_for` 直接读 `os.environ`，若等到 `app.config` 导入才加载，
像 `tools/free-model-live-check.py` 这类直接 import `app.llm.client` 的入口就会读不到 Key。
已存在的真实环境变量优先级更高（load_dotenv 默认不覆盖），不会覆盖部署时注入的值。
"""

from dotenv import load_dotenv

load_dotenv()
