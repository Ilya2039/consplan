# debug_gigachat.py
from core.settings import settings
from langchain_gigachat import GigaChat
from gigachat.exceptions import AuthenticationError

print("SCOPE:", settings.GIGACHAT_SCOPE)
print("MODEL:", settings.GIGACHAT_MODEL)
print("AUTH len:", len(settings.GIGACHAT_AUTH))
print("AUTH preview:", (settings.GIGACHAT_AUTH[:8] + "...") if settings.GIGACHAT_AUTH else "<EMPTY>")

try:
    llm = GigaChat(
        credentials=settings.GIGACHAT_AUTH or "",
        verify_ssl_certs=settings.GIGACHAT_VERIFY_SSL,
        scope=settings.GIGACHAT_SCOPE,
        model=settings.GIGACHAT_MODEL,
        profanity_check=False,
        timeout=settings.GIGACHAT_TIMEOUT,
    )
    out = llm.invoke("ping").content
    print("OK:", repr(out[:120]))
except AuthenticationError as e:
    print("401 Unauthorized — проверь GIGACHAT_AUTH / GIGACHAT_SCOPE / GIGACHAT_MODEL")
    print(e)
except Exception as e:
    print("Other error:", type(e).__name__, e)