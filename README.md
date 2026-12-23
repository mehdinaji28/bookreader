# 🌐 Local Translate Tool

ابزار ترجمه لوکال و آفلاین با Ollama — فایل‌های PDF، Word و EPUB رو باز کنید، صفحه به صفحه ترجمه کنید و با AI چت کنید.

## ⚙️ پیش‌نیازها

- **Python 3.10+**
- **Node.js 18+**
- **Ollama** نصب و اجرا: https://ollama.ai
- مدل پیش‌فرض `qwen3:4b-instruct` (یا هر مدل دلخواه؛ روی GPU شش‌گیگی مدل‌های بزرگ‌تر از حدود ۵ گیگ کند می‌شوند):
  ```bash
  ollama pull qwen3:4b-instruct
  ```

## 🚀 اجرا

### 1. Backend
```bash
cd backend
pip install -r requirements.txt
copy .env.example .env
python -m uvicorn main:app --reload --port 8000
```

در `backend/.env` آدرس Ollama (`OLLAMA_BASE_URL`) و مدل پیش‌فرض (`DEFAULT_MODEL`) را تنظیم کنید.
اگر مدل انتخاب‌شده نصب نباشد، برنامه به‌جای مدل دیگری خطا می‌دهد و می‌گوید کدام مدل را `ollama pull` کنید.
UI آخرین مدلی را که انتخاب کرده‌اید به خاطر می‌سپارد.

### 2. Frontend
```bash
cd frontend
npm install
npm run dev
```

### 3. باز کنید
مرورگر را باز کنید: **http://localhost:5173**

### تست‌ها
از ریشه‌ی پروژه:
```bash
pip install -r backend/requirements-dev.txt
python -m pytest -q backend
```
تست‌ها Ollama واقعی را صدا نمی‌زنند و به پوشه‌ی `uploads` دست نمی‌زنند.

## 📖 نحوه استفاده

1. روی **Open File** کلیک کنید و فایل PDF/DOCX/EPUB انتخاب کنید
2. فایل بارگذاری می‌شه و صفحه اول نمایش داده میشه
3. دکمه **Translate This Page** رو بزنید تا ترجمه بشه
4. هر متنی از سند یا ترجمه رو **سلکت** کنید → در چت‌باکس سوال بپرسید
5. با دکمه‌های ◀ ▶ بین صفحات حرکت کنید
