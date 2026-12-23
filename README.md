# 🌐 Local Translate Tool

ابزار ترجمه لوکال و آفلاین با Ollama — فایل‌های PDF، Word و EPUB رو باز کنید، صفحه به صفحه ترجمه کنید و با AI چت کنید.

## ⚙️ پیش‌نیازها

- **Python 3.10+**
- **Node.js 18+**
- **Ollama** نصب و اجرا: https://ollama.ai
- مدل gemma3 (یا هر مدل دلخواه):
  ```bash
  ollama pull gemma3:4b
  ```

## 🚀 اجرا

### 1. Backend
```bash
cd backend
pip install -r requirements.txt
python -m uvicorn main:app --reload --port 8000
```

### 2. Frontend
```bash
cd frontend
npm install
npm run dev
```

### 3. باز کنید
مرورگر را باز کنید: **http://localhost:5173**

## 📖 نحوه استفاده

1. روی **Open File** کلیک کنید و فایل PDF/DOCX/EPUB انتخاب کنید
2. فایل بارگذاری می‌شه و صفحه اول نمایش داده میشه
3. دکمه **Translate This Page** رو بزنید تا ترجمه بشه
4. هر متنی از سند یا ترجمه رو **سلکت** کنید → در چت‌باکس سوال بپرسید
5. با دکمه‌های ◀ ▶ بین صفحات حرکت کنید
