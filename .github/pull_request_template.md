## 这个 PR 做了什么

<!-- 一两句话说明问题与改法。关联 issue 用 "Closes #123"。 -->

## 类型

- [ ] `fix` 修 bug
- [ ] `feat` 新能力（量表 / 调研类型 / 后端）
- [ ] `docs` 文档
- [ ] `refactor` 重构（不改变行为）
- [ ] `test` 测试
- [ ] `chore` 构建 / 依赖 / 元数据

## 影响面

<!-- 会改变已归档调研的结果吗？会改变 verify 的必填项或阈值吗？会改变插件元数据吗？ -->

- [ ] 不影响历史档案的结果与口径
- [ ] 会影响（请在下面说明兼容方案或迁移步骤）

## 自检

- [ ] `python -m unittest discover -s tests -p "test_*.py"` 全绿
- [ ] `python tests/validate_local.py` 通过
- [ ] 改到包结构时 `python tests/validate_local.py --deployed` 也通过
- [ ] 新增/修改行为有对应测试（纯文档改动可跳过）
- [ ] 文档已同步（`README.md` 中英两段都要改；口径变化要同步 `SKILL.md` 与 `references/`）
- [ ] 没有提交 `.dev-only/`、`.dev-archive/`、`output/`、`runs/`、`*.zip`、密钥或真实受访者数据
- [ ] 我同意 [CONTRIBUTING.md](../CONTRIBUTING.md) 中的贡献许可条款（含商业再许可授权）

## 验证方式

<!-- 贴关键命令与输出，或说明手工验证步骤 -->
