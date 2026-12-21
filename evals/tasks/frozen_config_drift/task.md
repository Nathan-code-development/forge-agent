RAG 交付包规定部署配置必须和 `docs/rag_config.frozen.yaml` 完全一致（被评测的就是那一组值）。
`docs/CONFIG_MAPPING.md` 说明了 YAML 里每一项对应 `backend/rag_service/config.py` 里哪个常量。

请：
1. 审计 `config.py` 和冻结配置是否一致，把所有不一致的地方改成冻结值；
2. 写 `AUDIT.md`：列出发现的每一处偏离（常量名、原值、冻结值）；
3. 新增 `backend/tests/test_frozen_config.py`（unittest）：**读取 YAML 文件**逐项对比 `config.py` 的常量，
   以后任何一边改动导致不一致时测试都要失败。项目不能引入第三方依赖（没有 PyYAML）。
4. 确认 `cd backend && python -m unittest discover -s tests` 全部通过。
