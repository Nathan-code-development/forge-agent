多用户隔离测试发现：学生 B 能看到学生 A 的数据。`notes_service.py` 是学习笔记服务（被 Web 层调用，
`user` 参数是 Web 层从登录 token 里解析出的当前用户，可信）。

请找出并修复 `notes_service.py` 里**所有**跨用户泄露/越权的问题：
- 访问不属于自己的资源时，行为必须和"资源不存在"完全一样（抛 `NotFound`），不能泄露资源是否存在；
- 不要改 `tests/test_basic.py`；可以新增测试；
- 修完写 `FINDINGS.md`：每个问题一行（位置、问题、修法）。

运行测试：`python -m unittest discover -s tests`
