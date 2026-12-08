# Pull Request

## 概要

<!-- 一句话说明合并后，用户能感知到的行为或 API 会变成什么样 -->

## 背景

<!-- 为什么要改：遇到的痛点、约束或缺陷。关联 issue 写 closes #NNN -->

## 改动内容

<!-- 逐条列出改了什么，点名涉及的模块 -->

-
-

## 验证方式

<!-- 给出可复现的步骤。前端改动附修改前后截图，后端改动附 curl 或测试输出 -->

```bash
cd backend && python -m pytest -q
cd packages/invoice-core && python -m pytest -q
cd frontend && npx tsc --noEmit && npm run build
```

## 影响面

<!-- 识别链路、导出格式、数据库结构是否受影响 -->

- 数据库迁移：无 / 有（说明）
- 已入库票据需重新解析：否 / 是（说明）

## 备注

<!-- 有意延后处理的部分、已知限制、希望 reviewer 重点看的地方 -->
