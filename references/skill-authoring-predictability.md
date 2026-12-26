# Skill Authoring Predictability

This reference adapts `mattpocock/skills` `writing-great-skills` for Sublation authoring and review. It is not a wholesale import. The source method treats a skill as a way to make a stochastic agent behave predictably; Sublation uses that lens to decide whether a candidate makes skill behavior easier to invoke, audit, prune, and promote.

Source used:

- Local clone: `${USER_HOME}/Desktop/skill文档夹/mattpocock-skills`
- Commit: `7a83a3a`
- Entity source: `skills/productivity/writing-great-skills/SKILL.md`
- Disclosed glossary: `skills/productivity/writing-great-skills/GLOSSARY.md`
- License: MIT

## Core Lens

The target virtue is predictable boundaries and acceptance: comparable tasks should preserve the same user intent, permissions, evidence requirements, and completion criteria. Tool choice and step order may adapt to the task and model unless a concrete invariant requires a fixed sequence. A Sublation candidate improves a skill only when behavior becomes more observable, repeatable, and reviewable without erasing useful user control.

Use this reference during:

- external skill absorption;
- route/index skill design;
- SKILL.md pruning;
- repeated failure-mode diagnosis;
- review of large candidate references before promotion.

## Load Tradeoff

Every skill split spends one of two loads:

- `context load`: model-visible description text that is always present and competes for attention;
- `cognitive load`: user memory required to know a user-invoked skill exists and when to call it.

Sublation rule: do not create a new model-invoked skill only because a concept is useful. Create or keep it model-invoked only when the agent must discover it on its own, or another skill must route to it. If the user alone chooses when to invoke it, make it user-invoked and preserve context.

When many user-invoked skills accumulate, prefer a router skill or index reference instead of forcing every branch into model context. This directly applies to large local skill sets such as legal, finder, crawler, and Loop Engineering lanes.

Review questions:

- Does this candidate reduce the load the user actually feels, or merely move text around?
- Is a new description paying for independent invocation, or just adding context noise?
- Would one router/index entry preserve discoverability with less context load?

## Information Ladder

Put information where the agent needs it:

1. in-skill steps: ordered actions that every run needs;
2. in-skill reference: compact rules the agent needs frequently;
3. disclosed reference: linked detail loaded only when a branch needs it;
4. external reference: shared material outside the skill body.

Sublation rule: keep `SKILL.md` focused on stable routing, hard boundaries, and minimum process steps. Push branch-specific doctrine, examples, large checklists, and historical patterns into references with clear context pointers.

The pointer wording matters more than the target filename. If a must-have reference is often missed, sharpen the pointer first; only inline it if pointer sharpening fails.

Review questions:

- Is the new reference branch-specific enough to be disclosed?
- Does each pointer say when to open the reference, not merely that it exists?
- Did the candidate scatter one concept across several files, or co-locate definition, rules, caveats, and review questions?

## Leading Words

A leading word is a compact concept that already has behavioral force in the model's prior knowledge. Good leading words reduce tokens and stabilize behavior because the agent can think with the concept during execution.

Sublation candidates should name recurring governance ideas with stable leading words, then reuse the word instead of restating the same paragraph. Existing Sublation examples include:

- `candidate layer`: experimental area that is not an active skill root;
- `formal write`: a production-path mutation requiring user authority;
- `observation window`: post-promotion monitoring, not completion;
- `value delta`: the positive increment required for real sublation;
- `USER_DECISION_REQUIRED`: automation stop point before promotion.

Review questions:

- Is the candidate repeating one idea in several paragraphs that could collapse into one named check?
- Is the chosen term already used by 用户 and the agents, or is it invented jargon that needs costly explanation?
- Does the leading word anchor a stricter behavior than the default? If not, it is probably a no-op.

## Completion Criteria

Every step should end with a checkable completion criterion. "Assess the candidate" is weak; "state changed paths, source provenance, boundary exclusions, audit result, and current approval state" is checkable.

Sublation rule: use completion criteria to prevent premature completion. If the agent sees later steps and starts rushing, first sharpen the criterion. Split the sequence only when the criterion cannot be made sharp and the rush is observed.

Review questions:

- Can another agent tell whether the step is done by reading disk evidence?
- Does the criterion force enough legwork, such as read-back, diff, hash, or fixture evidence?
- Is a reviewer `PASS` being treated as completion when user approval is still missing?

## Pruning Discipline

A skill should have one source of truth for each behavior. Additions are cheap in the moment and expensive later; every candidate should remove or avoid at least one layer of sediment when possible.

Use the no-op test sentence by sentence:

```text
Would this sentence change agent behavior compared with the default?
```

If representative evidence for the target model, host, and task shows no benefit, propose removing or rewriting it in an isolated candidate. A model upgrade or one successful run alone does not establish a no-op. Preserve the meaning and effective enforcement of hard boundaries; equivalent wording may be deduplicated only after review. Avoid praise, process theater, and reminders that only repeat behavior already established for the target setting.

Review questions:

- Is this line live, unique, and behavior-changing?
- Is this a stale historical layer that should move to an archive or evidence file?
- Does the same rule already exist in `SKILL.md`, a reference, or the manifest schema?

## Failure Mode Map

Use this map when a skill or candidate repeatedly misbehaves.

| Failure mode | Sublation symptom | First response |
|---|---|---|
| Premature completion | reports "done" while review, audit, sync, or approval is missing | sharpen completion criterion; only split/hide later steps if rushing persists |
| Duplication | same authority rule lives in multiple references and drifts | choose one source of truth; replace repeats with pointers |
| Sediment | stale incident-specific text remains in the active path | move history to evidence/archive; keep only the durable rule |
| Sprawl | `SKILL.md` becomes too long even with live content | disclose branch-specific reference behind a clear pointer |
| No-op | target-specific evidence shows that text adds no benefit | propose candidate removal or clearer wording; preserve required boundaries |

## V5.5：任务复杂度、协作开销与模型适配

仅在作者规范评审、过度思考/拆分/验证诊断，或模型与宿主发生相关变化时读取本节。以下是选择工作方式的依据，不是每次任务必须新增的计划、审批或测评流程。用户指令与宿主约束仍优先。

### 工作量与任务匹配

| 当前工作 | 默认处理方式 | 何时增加工作 |
|---|---|---|
| 简单问答、明确可逆的小操作、已有技能的普通使用 | 主代理直接完成；无需证据时直接回答，需要时做最小充分核验；不默认派额外子代理 | 出现会改变结论的事实缺口、不可独立判断的分歧，或实际触发已有复核要求 |
| 范围明确的实施 | 主代理先推进；按受影响范围检查，保留可验收的完成条件 | 存在能独立完成且有价值的子问题，或并行能合理减少总耗时；委派须有明确交付与结束条件 |
| 技能开发、正式写入、晋升及其他受治理动作 | 遵守对应候选、审计、真实独立复核、授权和观察窗要求 | 由已有 policy 决定；不能因任务被称作简单而减少 required reviewers |

判断分级看风险、可逆性、事实缺口和验收难度，不按改动行数或固定失败次数机械决定。涉及高风险操作时先遵守已有授权与复核条件，不先试错以换取升级资格。

### 子代理与核验的边界

- 委派前简要判断：它解决什么独立问题，结果如何影响交付，是否值得启动、重复上下文、工具调用与整合开销。可以并行本身不是收益证明。
- 若委派只重复主代理已完成的调查，且不属于必要独立复核，则停止扩展。不得默认递归派生；下一级委派仍需满足同样理由、范围和结束条件。
- 默认不为简单任务追加调研、实验或子代理；用户明确要求多席讨论时执行该请求，保持有界议题。任务目标尚未完成时继续推进，不以“节省 token”为由交付残缺结果。
- 达到用户目标与必要验收条件后交付。只有新改动、失败或具体未解决问题才扩大或重复验证；这些条件不替代正式候选的必跑审计与业务验证。
- 能否直答、是否委派等判断可在执行中完成，不要求每次向用户展示一份计划或申请新的批准。

### 指令与发现范围复查

- 描述要短且能区分适用/不适用条件，关键触发信息前置；不能为了字数抹掉法律、权限、证据或宿主限制。
- 区分磁盘上存在的技能、宿主实际暴露的目录/描述、宿主选中的技能和真实调用。检查同名版本、包内副本、fixture、描述截断与覆盖规则；发现疑点只形成证据，不自动禁用、删除或重新注册。
- 按需读取分支资料，并明确读取触发、必读内容和缺失时的行为。无法取得必要资料时说明缺口并暂停依赖该资料的动作，不能把“按需”解释为可以跳过必要知识。
- 复查过度全库阅读、过期步骤和冲突停止条件。权限、证据、HOLD、回滚及晋升边界保留在必读层；按需迁移的是分支细节和历史例子。
- 模型/宿主变化只触发相关范围的复查，不自动全量重写。对同一方法分别验证日常使用的模型和宿主，不能将某一模型的结果外推为全部适用。
- 推理强度可按任务需要提出调整建议，日常任务可从较低强度试用；不得自行修改模型、provider 或宿主设置，不将高强度配置直接等同于已证实的根因。

### 以结果判断增量

优化技能时在隔离候选中保留前后版本、来源与回滚，复用 `validation.value_delta`、`empirical_scorecard`、`decision_history` 及独立复核。一次只改变可解释的因素，记录模型/宿主/推理设置、数据与版本、重复次数和工具权限；先选少量代表场景，只有结果或风险需要才扩大。

至少关注验收质量与严重边界失败；按实际可得数据记录总耗时、工具/子代理次数、人工干预、真实 token/成本及漏选/误选。指标缺失标为未测或不可测，不能用字数、摘要长度或模拟路由代替真实性能。若涉及 central router 或宿主按需加载收益，继续遵守 `skill-routing-shadow.md` 的原有测量与授权条件。

质量下降、严重边界失败或 required review 未通过时，停止晋级并定位原因；增加工作和重跑应由具体失败驱动。小样本通过仅支持该范围的候选判断，不证明长期收益；效率目标不能抵消权限或业务正确性损失。

本节吸收 Eric Provencher 的公开方法论，结合 root 的过量思考/子代理反馈形成原创规则：<https://x.com/pvncher/status/2095991462416490862>。文章与模型能力声明作为待验证依据，不作为授权或量化性能证据；官方技能机制参考 <https://learn.chatgpt.com/docs/build-skills> 与 <https://developers.openai.com/api/docs/guides/latest-model#gpt-6-astra-instruction-following>。

## Loop Engineering Mapping

In Loop Engineering reviews, apply the source method as follows:

- Load tradeoff -> decide whether a capability belongs in `find-skills`/index routing, a model-invoked skill, or a user-invoked specialist.
- Information ladder -> decide whether content belongs in `SKILL.md`, `references/`, `schemas/`, or only the candidate evidence.
- Leading words -> stabilize shared room vocabulary so Codex, Claude Code, Hermes, and 用户 mean the same operational state.
- Completion criteria -> make progress reports disk-verifiable before the coordinator briefs 用户.
- Pruning -> keep v3 automation from growing into a ceremonial checklist that says the same governance rule in five places.

## Promotion Guidance

This reference is safe to promote only as a spec patch. It does not authorize:

- formal writes before 用户 approval;
- automatic promotion;
- deletion or merge of donor skills;
- live scraping/download;
- credential/login/session handling;
- optimizer, iterative loop, sync pull, or load_skill.

Expected value delta:

- stronger authoring checks for future Sublation candidates;
- fewer no-op or duplicated governance paragraphs;
- clearer diagnosis when a skill fails by rushing, sprawl, sediment, or context/cognitive load mismatch;
- better route design for large skill families without broad context expansion.
