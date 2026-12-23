import httpx
import json
import re
from typing import AsyncGenerator

OLLAMA_BASE_URL = "http://127.0.0.1:11434"
DEFAULT_MODEL = "gemma4:latest"

SUPPORTED_LANGUAGES = {
    "fa": {"name": "فارسی (Persian)", "target_name": "Persian (Farsi)"},
    "en": {"name": "English", "target_name": "English"},
    "ar": {"name": "العربية (Arabic)", "target_name": "Arabic"},
    "fr": {"name": "Français (French)", "target_name": "French"},
    "de": {"name": "Deutsch (German)", "target_name": "German"},
    "es": {"name": "Español (Spanish)", "target_name": "Spanish"},
    "tr": {"name": "Türkçe (Turkish)", "target_name": "Turkish"},
    "ru": {"name": "Русский (Russian)", "target_name": "Russian"},
    "zh": {"name": "中文 (Chinese)", "target_name": "Chinese"},
}

# کش قابلیت تفکر مدل‌ها تا فقط برای مدل‌های thinking مثل gemma4 ارسال think=False انجام شود
_thinking_support_cache: dict[str, bool] = {}


def get_target_name(lang_code: str) -> str:
    return SUPPORTED_LANGUAGES.get(lang_code, {}).get("target_name", lang_code)


async def list_models() -> list[str]:
    """لیست مدل‌های موجود در Ollama"""
    async with httpx.AsyncClient(timeout=10.0, trust_env=False) as client:
        try:
            response = await client.get(f"{OLLAMA_BASE_URL}/api/tags")
            response.raise_for_status()
            data = response.json()
            return [m["name"] for m in data.get("models", [])]
        except Exception:
            return []


async def _resolve_model(model: str) -> str:
    models = await list_models()
    if not models:
        return model or DEFAULT_MODEL
    if model in models:
        return model
    for m in models:
        if m.startswith(model) or model.startswith(m.split(":")[0]):
            return m
    return models[0]


async def _supports_thinking(model: str) -> bool:
    """بررسی پشتیبانی مدل از قابلیت thinking برای غیرفعال‌سازی آن جهت سرعت ۲۰ برابری"""
    if model in _thinking_support_cache:
        return _thinking_support_cache[model]

    supports = False
    try:
        async with httpx.AsyncClient(timeout=5.0, trust_env=False) as client:
            resp = await client.post(f"{OLLAMA_BASE_URL}/api/show", json={"name": model})
            if resp.status_code == 200:
                caps = resp.json().get("capabilities", [])
                supports = "thinking" in caps
    except Exception:
        supports = "gemma4" in model.lower()

    _thinking_support_cache[model] = supports
    return supports


def _build_translation_prompt(
    text: str,
    target_name: str,
    prev_context: str = "",
    next_context: str = "",
) -> str:
    boundary_info = ""
    if prev_context or next_context:
        boundary_info = "\n\nCROSS-PAGE SENTENCE BOUNDARY CONTEXT (For reference ONLY):\n"
        if prev_context:
            boundary_info += f'- Ending text from previous page: "...{prev_context[-350:]}"\n'
        if next_context:
            boundary_info += f'- Starting text on next page: "{next_context[:350]}..."\n'
        boundary_info += (
            "IMPORTANT BOUNDARY INSTRUCTION: Sentences may be split across page borders. "
            "Use the surrounding context so that any incomplete sentence at the start or end "
            "is understood with its complete subject/verb/grammar, and translate the current page's content cleanly and naturally. "
            "Do NOT translate unrelated paragraphs from the other pages."
        )

    return f"""You are an elite, highly skilled professional book translator and academic editor.

Task: Translate the following text accurately into natural, fluent, and highly articulate {target_name}.

CRITICAL RULES & GUIDELINES:
1. CONTEXT & DOMAIN EXPERTISE:
   - Carefully infer the academic, technical, or literary subject of the text.
   - Use standard, established specialized terminology in {target_name}. Never produce literal or nonsensical machine translations.
2. STRUCTURAL PRESERVATION:
   - Faithfully retain the exact document hierarchy and layout using clean Markdown.
   - Retain headings and titles as Markdown headings (e.g. ## or bold).
   - Keep distinct paragraphs cleanly separated by a blank line.
   - Keep bullet points, numbered lists, citations, and formulas intact.
3. KEY TERMINOLOGY:
   - If translating to Persian or non-English, keep important English technical acronyms or terms in parentheses on their first occurrence (e.g., «مدل‌های زبانی بزرگ (LLMs)»).
4. OUTPUT PURITY:
   - Output ONLY the translated content.
   - NEVER add introductions, greetings, meta-commentary, or notes like "Here is the translation".{boundary_info}

Text to translate:
{text}

Translation:"""


def _is_valid_translation(original_text: str, translated_text: str, target_lang: str) -> bool:
    """اعتبارسنجی کیفیت اولیه ترجمه"""
    if not translated_text or len(translated_text.strip()) < 10:
        return False

    if target_lang in ["fa", "ar"]:
        persian_chars = len(re.findall(r'[\u0600-\u06FF\uFB8A\u067E\u0686\u06AF]', translated_text))
        total_letters = len(re.findall(r'\w', translated_text))
        if total_letters > 0 and (persian_chars / total_letters) < 0.35:
            return False

    return True


async def translate_text(
    text: str,
    target_lang: str = "fa",
    model: str = DEFAULT_MODEL,
    attempt: int = 1,
    prev_context: str = "",
    next_context: str = "",
) -> str:
    """ترجمه متن به همراه اعتبارسنجی خودکار، کانتکست صفحات مجاور و تکرار"""
    model = await _resolve_model(model)
    target_name = get_target_name(target_lang)
    prompt = _build_translation_prompt(text, target_name, prev_context, next_context)

    if attempt > 1:
        prompt = (
            f"IMPORTANT: Your previous output failed language verification. "
            f"Ensure the translation is completely in {target_name} and strictly follows the original layout.\n\n"
            + prompt
        )

    payload: dict = {
        "model": model,
        "prompt": prompt,
        "stream": False,
        "keep_alive": "15m",
        "options": {
            "temperature": 0.25 if attempt == 1 else 0.4,
            "top_p": 0.9,
        },
    }
    if await _supports_thinking(model):
        payload["think"] = False

    async with httpx.AsyncClient(timeout=180.0, trust_env=False) as client:
        response = await client.post(f"{OLLAMA_BASE_URL}/api/generate", json=payload)
        response.raise_for_status()
        result = response.json()
        translated = result.get("response", "").strip()

        if not _is_valid_translation(text, translated, target_lang) and attempt < 2:
            return await translate_text(
                text,
                target_lang,
                model,
                attempt=attempt + 1,
                prev_context=prev_context,
                next_context=next_context,
            )

        return translated


async def refine_translation(
    original_text: str,
    current_translation: str,
    target_lang: str = "fa",
    model: str = DEFAULT_MODEL,
) -> str:
    """بازنویسی و بهبود ترجمه فعلی برای خوانایی و شیوایی بیشتر"""
    model = await _resolve_model(model)
    target_name = get_target_name(target_lang)

    prompt = f"""You are a master literary and academic editor in {target_name}.

You are given:
1. The ORIGINAL source text.
2. A DRAFT translation in {target_name}.

YOUR TASK:
Polish and significantly enhance the draft translation.
- Improve sentence flow, natural cadence, and readability.
- Fix any awkward phrasing, overly literal translations, or grammatical issues.
- Preserve the exact Markdown formatting, headers, paragraphs, and bullet points.
- Output ONLY the polished {target_name} text, with no explanations or preamble.

ORIGINAL TEXT:
{original_text}

DRAFT TRANSLATION:
{current_translation}

POLISHED TRANSLATION:"""

    payload: dict = {
        "model": model,
        "prompt": prompt,
        "stream": False,
        "keep_alive": "15m",
        "options": {
            "temperature": 0.35,
            "top_p": 0.9,
        },
    }
    if await _supports_thinking(model):
        payload["think"] = False

    async with httpx.AsyncClient(timeout=180.0, trust_env=False) as client:
        response = await client.post(f"{OLLAMA_BASE_URL}/api/generate", json=payload)
        response.raise_for_status()
        result = response.json()
        return result.get("response", "").strip()


async def chat_with_context(
    selected_text: str,
    question: str,
    context: str = "",
    model: str = DEFAULT_MODEL,
) -> str:
    """چت با هوش مصنوعی بر اساس متن انتخاب‌شده"""
    model = await _resolve_model(model)
    prompt = f"""You are an insightful and knowledgeable reading assistant.
The user is studying a document and has highlighted the following excerpt:

Highlighted Excerpt:
"{selected_text}"

{f'Broader Document Context: {context}' if context else ''}

User's Question: {question}

Instructions:
- Provide a clear, thorough, and highly accurate answer based on the highlighted text and its context.
- If the question is asked in Persian (Farsi), reply in fluent Persian. Otherwise, answer in the questioner's language.
- Format your response with clear Markdown (bullet points, bold highlights) for effortless reading."""

    payload: dict = {
        "model": model,
        "prompt": prompt,
        "stream": False,
        "keep_alive": "15m",
        "options": {
            "temperature": 0.6,
        },
    }
    if await _supports_thinking(model):
        payload["think"] = False

    async with httpx.AsyncClient(timeout=180.0, trust_env=False) as client:
        response = await client.post(f"{OLLAMA_BASE_URL}/api/generate", json=payload)
        response.raise_for_status()
        result = response.json()
        return result.get("response", "").strip()


async def stream_translate(
    text: str,
    target_lang: str = "fa",
    model: str = DEFAULT_MODEL,
    prev_context: str = "",
    next_context: str = "",
) -> AsyncGenerator[str, None]:
    """ترجمه استریمی پرسرعت با پشتیبانی از کانتکست مرز صفحات"""
    model = await _resolve_model(model)
    target_name = get_target_name(target_lang)
    prompt = _build_translation_prompt(text, target_name, prev_context, next_context)

    payload: dict = {
        "model": model,
        "prompt": prompt,
        "stream": True,
        "keep_alive": "15m",
        "options": {
            "temperature": 0.25,
            "top_p": 0.9,
        },
    }
    if await _supports_thinking(model):
        payload["think"] = False

    async with httpx.AsyncClient(timeout=240.0, trust_env=False) as client:
        async with client.stream(
            "POST",
            f"{OLLAMA_BASE_URL}/api/generate",
            json=payload,
        ) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                if line:
                    try:
                        data = json.loads(line)
                        if token := data.get("response"):
                            yield token
                    except json.JSONDecodeError:
                        continue
