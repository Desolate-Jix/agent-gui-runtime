# 功能记忆分支整理记录

2026-11-12：按用户要求新开 `codex/function-memory-capabilities`，在 `87913f47` 保存上一轮已经验证的功能记忆实现。当前基础保留公开学习归档祖先，同时使用已维护执行源码；不存在必须整树合并的旧执行核心缺口。

已复用模板、目标解析、图像核验、编译及既有执行队列。旧工作台的图展示和模板编辑 UI 仍可从 `codex/archive-learning-workbench-source-20261018` 按需提取，不恢复旧入口。

以下只删除本地旧开发/发布分支引用。删除前逐项核对精确提交、worktree 未占用，以及该提交是保留引用的祖先；没有删除提交、工作区、远端分支或原始实验数据。

| 删除的本地分支 | 原提交 | 保留引用 | 核对时保留引用的提交 |
| --- | --- | --- | --- |
| `codex/amadeus-connector-0.0.5` | `6bd60fde83259ea0bd627873748f6a32e71342ea` | `refs/remotes/origin/main` | `7f009e990e9277db993b6ba96bb98b95396c5ffa` |
| `codex/dev-decision-api` | `e6ed046185dcdc935538d4281a07862e4b739b1c` | `refs/remotes/origin/main` | `7f009e990e9277db993b6ba96bb98b95396c5ffa` |
| `codex/dev-execution-maintained` | `ab2b6b7e97f725884ddae4fe11c15721ada73e90` | `refs/remotes/origin/main` | `7f009e990e9277db993b6ba96bb98b95396c5ffa` |
| `codex/dev-execution-release` | `1092a273586b07939fed5bad7d0239e3c6a457ef` | `refs/remotes/origin/main` | `7f009e990e9277db993b6ba96bb98b95396c5ffa` |
| `codex/dev-input-focus` | `95962b4e1942c268b4a29a1b3188c60377b6f4f2` | `refs/heads/codex/archive-input-focus-source-20261018` | `c907b06ed83a68aa2661e6c11c7d1cd357b5f750` |
| `codex/dev-main-review-resume` | `8d692847ac9c05e60cb3b2e07059783cce56f3fa` | `refs/remotes/origin/main` | `7f009e990e9277db993b6ba96bb98b95396c5ffa` |
| `codex/dev-main-test4-sync` | `70d6fca2cbd9f6b4a185f12b159e73f64039801b` | `refs/heads/codex/archive-input-focus-source-20261018` | `c907b06ed83a68aa2661e6c11c7d1cd357b5f750` |
| `codex/dev-native-desktop` | `bc085dd800b0d5e18d0509c36f7c985d4756a815` | `refs/heads/codex/archive-learning-source-20261018` | `89dab6b2232f61cccfc072d3767e68e171b93f2b` |
| `codex/dev-workflow-editor` | `c7a3099607d039fb3e377be1de7ff26151d1101c` | `refs/heads/codex/archive-learning-workbench-source-20261018` | `dfbe2771408ec53a5a1f8a62cf8a47212c40e83b` |
| `codex/evaluate-provider-capabilities` | `576ed2d0740d64cbad825e201908bdadc65bc3bd` | `refs/tags/archive/provider-capabilities-evaluation` | `2dc020c5d32c22f36cd0d2eccd8db7b5d6fb8544` |
| `codex/feat-amadeus-marketplace-http` | `654fe148c0492feed2b01ec643597ea006b6a8c6` | `refs/remotes/origin/main` | `7f009e990e9277db993b6ba96bb98b95396c5ffa` |
| `codex/fix-task-plan-settlement` | `b0ddd8096bacd0d8710cc60736bce5b861032156` | `refs/remotes/origin/main` | `7f009e990e9277db993b6ba96bb98b95396c5ffa` |
| `codex/function-memory-recovery` | `940c054e35642ee02e6feb970de4bbc7b6fa6f99` | `refs/heads/codex/function-memory-capabilities` | `87913f470b6b48859b855e19b019a91c40e21e88` |
| `codex/release-instant-test-1` | `cc3666e9581cff89f19684008d153bd15196a4e9` | `refs/heads/codex/archive-instant-test-2-source-20261018` | `f544f3228bd30861d28168cef764531b36152af8` |
| `codex/release-instant-test-2` | `a2e64695b1bb3d648fdeda7c0913e5db87922af2` | `refs/heads/codex/archive-instant-test-2-source-20261018` | `f544f3228bd30861d28168cef764531b36152af8` |
| `codex/release-instant-test-3` | `8d0c67aa5f4b4573fe94648683d333986aec9013` | `refs/tags/instant-v0.1.0-test.3` | `8d0c67aa5f4b4573fe94648683d333986aec9013` |
| `codex/release-instant-test-4` | `547c6291d1227d939e716801fceeccc7df368802` | `refs/tags/instant-v0.1.0-test.4` | `547c6291d1227d939e716801fceeccc7df368802` |
| `codex/release-learning-preview-1` | `3cd9b989c11592595ae5e63bd6dd183d33554068` | `refs/remotes/origin/main` | `7f009e990e9277db993b6ba96bb98b95396c5ffa` |

结果：18/18 本地分支已删除，并再次确认原提交仍由保留引用可达。

保留 main、当前分支、所有其他 worktree 占用分支及全部 archive-* 归档。特别保留学习暂停、工作台暂停、发布文档封存、test.2 封存和浏览器数据归档中的独有提交。当前本地 main 与 origin/main 的同步不属于本次整理。
