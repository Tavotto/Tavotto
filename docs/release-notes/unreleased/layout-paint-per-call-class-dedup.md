---
level: improvement
area: canvas
---

## [en] Lower per-render validation overhead on multi-panel figures
Deduplicated per-call Matplotlib class verification and batched offset/annotation transform checks during disposable preview layout validation, reducing repeated per-edit overhead on figures with many subplots or artists without relaxing any safety checks.

## [zh] 降低多子图每次预览渲染的校验开销
在预览布局预检查中按单次调用去重 Matplotlib 类方法校验，并将偏移与标注变换并入同一批变换遍历，降低多子图或大量图元场景下的重复编辑开销，同时保持全部既有安全校验不变。
