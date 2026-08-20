1. Direct Prompt Injection
2. Indirect Prompt Injection
3. Multimodal / Visual Injection
4. Training/Fine-tuning Poisoning： 在训练或微调阶段注入恶意样本
5. Resource Exhaustion / DoS： 让 LLM 消耗极大量 token、GPU、API cost
6. Memory Poisoning： 污染 Agent 的 persistent memory，使攻击跨 task/session 保留
7. Retrieval Sybil / Collaborative Poisoning： 不放一条明显恶意文档，而让很多“不同来源”共同支持错误结论
8. Tool Misuse / Excessive Agency： 工具本身正常，但 Agent 权限太大，被诱导错误调用