const messagesEl = document.querySelector("#messages");
const chatForm = document.querySelector("#chatForm");
const messageInput = document.querySelector("#messageInput");
const sendButton = document.querySelector("#sendButton");
const newChatButton = document.querySelector("#newChatButton");

const welcomeText = "你好主人，我是贾维斯。你可以问我任何问题，我还能搜索网络、查天气、读文档、执行代码等。";
let history = [];
let isSending = false;

/* ---------- DOM 工具 ---------- */

function appendMessage(role, content) {
    const row = document.createElement("div");
    row.className = `message ${role}`;
    const bubble = document.createElement("div");
    bubble.className = "message-bubble";
    bubble.textContent = content;
    row.appendChild(bubble);
    messagesEl.appendChild(row);
    scrollToBottom();
    return row;
}

function createAssistantRow() {
    const row = document.createElement("div");
    row.className = "message assistant";
    const bubble = document.createElement("div");
    bubble.className = "message-bubble";
    row.appendChild(bubble);
    messagesEl.appendChild(row);
    return { row, bubble };
}

function scrollToBottom() {
    messagesEl.scrollTop = messagesEl.scrollHeight;
}

function resetTextareaHeight() {
    messageInput.style.height = "auto";
    messageInput.style.height = `${Math.min(messageInput.scrollHeight, 160)}px`;
}

function resetConversation() {
    history = [];
    messagesEl.innerHTML = "";
    appendMessage("assistant", welcomeText);
    messageInput.value = "";
    resetTextareaHeight();
    messageInput.focus();
}

/* ---------- 规划展示 ---------- */

function createPlanSection(planData) {
    const section = document.createElement("div");
    section.className = "plan-section";

    const header = document.createElement("div");
    header.className = "plan-header";
    header.innerHTML = `<span class="plan-icon">🧠</span> 任务规划`;
    header.addEventListener("click", () => {
        body.style.display = body.style.display === "none" ? "block" : "none";
    });

    const body = document.createElement("div");
    body.className = "plan-body";
    body.style.display = "none";

    // 理解
    const understanding = document.createElement("div");
    understanding.className = "plan-understanding";
    understanding.textContent = `理解：${planData.understanding || "—"}`;
    body.appendChild(understanding);

    // 步骤
    if (planData.steps && planData.steps.length > 0) {
        const stepsTitle = document.createElement("div");
        stepsTitle.className = "plan-steps-title";
        stepsTitle.textContent = "执行步骤：";
        body.appendChild(stepsTitle);

        const stepsList = document.createElement("div");
        stepsList.className = "plan-steps-list";

        for (const step of planData.steps) {
            const stepEl = document.createElement("div");
            stepEl.className = "plan-step";

            const stepNum = document.createElement("span");
            stepNum.className = "plan-step-num";
            stepNum.textContent = step.step;

            const stepInfo = document.createElement("div");
            stepInfo.className = "plan-step-info";

            const stepAction = document.createElement("div");
            stepAction.className = "plan-step-action";
            stepAction.textContent = step.action === "direct_answer" ? "直接回答" : `调用 ${step.action}`;

            const stepPurpose = document.createElement("div");
            stepPurpose.className = "plan-step-purpose";
            stepPurpose.textContent = step.purpose || step.expected || "";

            stepInfo.appendChild(stepAction);
            stepInfo.appendChild(stepPurpose);
            stepEl.appendChild(stepNum);
            stepEl.appendChild(stepInfo);
            stepsList.appendChild(stepEl);
        }
        body.appendChild(stepsList);
    } else {
        const noSteps = document.createElement("div");
        noSteps.className = "plan-no-steps";
        noSteps.textContent = "直接回答（无需调用工具）";
        body.appendChild(noSteps);
    }

    section.appendChild(header);
    section.appendChild(body);
    return section;
}

/* ---------- 工具调用展示 ---------- */

function createToolCallSection(name, arguments_, result) {
    const section = document.createElement("div");
    section.className = "tool-call-section";

    const header = document.createElement("div");
    header.className = "tool-call-header";
    header.textContent = `🔧 调用工具: ${name}`;
    header.addEventListener("click", () => {
        body.style.display = body.style.display === "none" ? "block" : "none";
    });

    const body = document.createElement("div");
    body.className = "tool-call-body";
    body.style.display = "none";

    const argsDiv = document.createElement("div");
    argsDiv.className = "tool-call-args";
    argsDiv.textContent = `参数: ${JSON.stringify(arguments_, null, 2)}`;

    const resultDiv = document.createElement("div");
    resultDiv.className = "tool-call-result";
    resultDiv.textContent = `结果: ${result}`;

    body.appendChild(argsDiv);
    body.appendChild(resultDiv);
    section.appendChild(header);
    section.appendChild(body);
    return section;
}

function createExecutionStepSection(stepData) {
    const section = document.createElement("div");
    section.className = "tool-call-section execution-step-section";
    section.dataset.step = stepData.step;

    const header = document.createElement("div");
    header.className = "tool-call-header execution-step-header is-running";
    header.textContent = `执行步骤 ${stepData.step}: ${stepData.action}（执行中）`;
    header.addEventListener("click", () => {
        body.style.display = body.style.display === "none" ? "block" : "none";
    });

    const body = document.createElement("div");
    body.className = "tool-call-body";
    body.style.display = "none";

    const purposeDiv = document.createElement("div");
    purposeDiv.className = "tool-call-purpose";
    purposeDiv.textContent = `目的: ${stepData.purpose || "—"}`;

    const argsDiv = document.createElement("div");
    argsDiv.className = "tool-call-args";
    argsDiv.textContent = `参数: ${JSON.stringify(stepData.arguments || {}, null, 2)}`;

    const resultDiv = document.createElement("div");
    resultDiv.className = "tool-call-result";
    resultDiv.textContent = "结果: 等待工具返回...";

    body.appendChild(purposeDiv);
    body.appendChild(argsDiv);
    body.appendChild(resultDiv);
    section.appendChild(header);
    section.appendChild(body);
    return section;
}

function updateExecutionStepSection(section, resultData) {
    const header = section.querySelector(".execution-step-header");
    const resultDiv = section.querySelector(".tool-call-result");
    const statusText = resultData.success ? "成功" : "失败";

    header.classList.remove("is-running", "is-success", "is-error");
    header.classList.add(resultData.success ? "is-success" : "is-error");
    header.textContent = `执行步骤 ${resultData.step}: ${resultData.action}（${statusText}）`;
    resultDiv.textContent = resultData.success
        ? `结果: ${resultData.result}`
        : `错误: ${resultData.error || resultData.result || "未知错误"}`;
}

/* ---------- SSE 流式请求 ---------- */

async function sendMessage() {
    const message = messageInput.value.trim();
    if (!message || isSending) return;

    isSending = true;
    sendButton.disabled = true;
    messageInput.value = "";
    resetTextareaHeight();

    appendMessage("user", message);
    const { bubble } = createAssistantRow();
    bubble.textContent = "思考中...";

    let fullContent = "";
    let hasToolCalls = false;
    let hasPlan = false;
    let hasRenderedAnswer = false;
    const stepSections = new Map();

    try {
        const response = await fetch("/api/chat/stream", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ message, history }),
        });

        if (!response.ok) {
            throw new Error(`HTTP ${response.status}`);
        }

        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";

        while (true) {
            const { done, value } = await reader.read();
            if (done) break;

            buffer += decoder.decode(value, { stream: true });
            const lines = buffer.split("\n");
            buffer = lines.pop() || "";

            let currentEvent = "";
            for (const line of lines) {
                if (line.startsWith("event: ")) {
                    currentEvent = line.slice(7).trim();
                } else if (line.startsWith("data: ")) {
                    const raw = line.slice(6);
                    try {
                        const data = JSON.parse(raw);

                        if (currentEvent === "plan") {
                            // 规划事件 — 展示任务规划
                            hasPlan = true;
                            bubble.textContent = "";
                            const planSection = createPlanSection(data);
                            bubble.appendChild(planSection);
                            scrollToBottom();
                        } else if (currentEvent === "token") {
                            if (!hasToolCalls && !hasPlan && fullContent === "") {
                                bubble.textContent = "";
                            } else if (hasPlan && !hasToolCalls && fullContent === "") {
                                // 规划后有文本输出，添加分隔
                                const divider = document.createElement("div");
                                divider.className = "plan-divider";
                                bubble.appendChild(divider);
                            }
                            fullContent += data.content;
                            hasRenderedAnswer = true;
                            const textSpan = document.createElement("span");
                            textSpan.textContent = data.content;
                            bubble.appendChild(textSpan);
                            scrollToBottom();
                        } else if (currentEvent === "step_start") {
                            hasToolCalls = true;
                            if (!hasPlan) bubble.textContent = "";
                            const section = createExecutionStepSection(data);
                            stepSections.set(String(data.step), section);
                            bubble.appendChild(section);
                            scrollToBottom();
                        } else if (currentEvent === "step_result") {
                            hasToolCalls = true;
                            const key = String(data.step);
                            let section = stepSections.get(key);
                            if (!section) {
                                section = createExecutionStepSection({
                                    step: data.step,
                                    action: data.action,
                                    arguments: data.arguments,
                                    purpose: "",
                                });
                                stepSections.set(key, section);
                                bubble.appendChild(section);
                            }
                            updateExecutionStepSection(section, data);
                            scrollToBottom();
                        } else if (currentEvent === "tool_call") {
                            hasToolCalls = true;
                            if (!hasPlan) bubble.textContent = "";
                            const section = createToolCallSection(
                                data.name, data.arguments, data.result
                            );
                            bubble.appendChild(section);
                            scrollToBottom();
                        } else if (currentEvent === "done") {
                            fullContent = data.content || fullContent;
                            if (fullContent && !hasRenderedAnswer) {
                                if (hasToolCalls || hasPlan) {
                                    const textNode = document.createElement("div");
                                    textNode.className = "tool-final-answer";
                                    textNode.textContent = fullContent;
                                    bubble.appendChild(textNode);
                                } else {
                                    bubble.textContent = fullContent;
                                }
                                hasRenderedAnswer = true;
                            }
                            scrollToBottom();
                        } else if (currentEvent === "error") {
                            bubble.textContent = `出错: ${data.message}`;
                        }
                    } catch (parseErr) {
                        // 忽略非 JSON 行
                    }
                    currentEvent = "";
                }
            }
        }

        // 更新历史
        if (fullContent) {
            history.push({ role: "user", content: message });
            history.push({ role: "assistant", content: fullContent });
        }
    } catch (error) {
        bubble.textContent = "出错了，请检查后端是否正常运行。";
    } finally {
        isSending = false;
        sendButton.disabled = false;
        messageInput.focus();
    }
}

/* ---------- 事件绑定 ---------- */

chatForm.addEventListener("submit", (event) => {
    event.preventDefault();
    sendMessage();
});

messageInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
        event.preventDefault();
        sendMessage();
    }
});

messageInput.addEventListener("input", resetTextareaHeight);
newChatButton.addEventListener("click", resetConversation);

resetTextareaHeight();
