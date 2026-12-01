"""车间规程改稿工具。

- logic：条文结构与引用重编号（纯函数，不依赖 Flask / 数据库）
- store：SQLite 现稿存取
- service：录入、拆条、并条（含退回）业务操作（不依赖 Flask）
- web：Flask 网页层
"""
