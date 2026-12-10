# Full-Stack Delivery and MA Review Standard

## 1. Prompt readiness

Before issuing a prompt, MA should know:
- user problem and target journey;
- existing frontend and backend owner;
- exact current route/contract and flags;
- durable state and identity boundary;
- dependencies and exclusions;
- visible acceptance outcome;
- focused verification approach.

A prompt may be large, but must be coherent and dependency-ordered. Size is not a substitute for integration design.

## 2. Delivery stages

prepared → implemented → engineer-operated → evidence-reported → MA-reviewed → accepted → integrated → released.

A pushed commit is not acceptance. A successful build is not end-to-end proof. A route that returns 200 is not a complete user journey.

## 3. Review the actual changed slice

Review source changes against:
- user outcome;
- domain ownership;
- authorization and scope;
- durable state transitions;
- job lifecycle and recovery;
- renderer/assets;
- UI states and accessibility;
- tests/evidence;
- exclusions and compatibility.

Do not re-review unrelated modules without a reason. Expand review when changes touch shared boundaries or a concrete failure indicates broader risk.

## 4. Evidence honesty

Separate:
- reported by implementer;
- source-reviewed by MA;
- independently rerun by MA;
- observed in a real browser journey;
- verified against two principals;
- operationally recovered after restart.

Never promote one evidence level into another. Record skipped/unrun checks plainly.

## 5. MA response

The review should state:
- accepted scope;
- accepted with limitations;
- not accepted and exact correction;
- closed as expected behavior;
- follow-up work to include in a future full-stack prompt.

After acceptance, update current state and progress. Do not create the next prompt before understanding what the current product now enables.
