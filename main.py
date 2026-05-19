from agent import run_agent


def chat_with_ai(user_input: str, history: list[dict[str, str]] | None = None) -> str:
    return run_agent(user_input, history)


if __name__ == "__main__":
    print("贾维斯 已启动，输入 exit / quit / q 可以退出。")

    chat_history: list[dict[str, str]] = []

    while True:
        user_input = input("\n你：").strip()

        if user_input.lower() in ["exit", "quit", "q"]:
            print("再见！")
            break

        if not user_input:
            print("请输入内容后再发送。")
            continue

        try:
            answer = chat_with_ai(user_input, chat_history)
        except Exception as exc:
            print(f"\nAI 调用失败：{exc}")
            continue

        print("\nAI：", answer)
        chat_history.append({"role": "user", "content": user_input})
        chat_history.append({"role": "assistant", "content": answer})
