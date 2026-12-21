# notes-api 2.3

团队笔记服务，只用 Node 内置模块（Node ≥ 20），没有第三方依赖。

```
npm start          # 默认端口 3000；NOTES_FILE=notes.json 可落盘
npm test
```

## 现有接口
| 方法 | 路径 | 说明 |
|---|---|---|
| GET | /notes | 全部笔记，**数组**，按 createdAt 升序 |
| POST | /notes | 新建：`{title, body?, tags?}`，返回 201 |
| GET | /notes/:id | 单条，找不到 404 |
| DELETE | /notes/:id | 删除，成功 204，找不到 404 |

笔记字段：`id, title, body, tags, createdAt, updatedAt`。错误一律返回 `{"error": "..."}`。
