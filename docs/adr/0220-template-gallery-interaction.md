# Template gallery interaction proposal

## Status
Discussion draft. This document intentionally contains no UI or AI execution code.

## Goal
Provide a Matplotlib-inspired gallery that helps a user choose a visual target for an existing plotting script without changing the source script implicitly.

## Proposed flow

1. Open the gallery from the existing asset/workspace navigation, not as a permanently pinned panel.
2. Select a template card with a static preview and a short description of the expected data shape.
3. Choose an existing editable script explicitly.
4. Show a preflight summary: source script, data references, output copy name, and the fields the template is allowed to change.
5. Require an explicit “Create copy” action. The source script remains untouched.
6. After the AI task returns, show the generated copy as a separate script with diff and run controls.

## Non-goals for the first implementation

- no silent script mutation
- no promise that every template can fit every data shape
- no new AI endpoint until the existing script-copy contract is agreed
- no second palette catalog; templates should reuse the existing palette/style system

## Boundary cases

- no editable script: disable the action and explain why
- missing or ambiguous data references: stop at preflight and ask the user to choose
- generated output is invalid or does not run: keep the original and mark the copy failed
- duplicate output name: ask for a new name; never overwrite automatically
- AI unavailable or request unconfirmed: do not claim a copy was created

## Acceptance criteria

- interaction is agreed before implementation
- the source script is byte-for-byte unchanged after a successful copy
- the generated copy has an explicit parent/source reference
- failures are recoverable without losing the original
