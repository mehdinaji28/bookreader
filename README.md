<div dir="rtl">

# BookReader

کتاب‌خوان آفلاین برای فایل‌های PDF، Word و EPUB که با مدل‌های Ollama روی کامپیوتر شخصی اجرا می‌شود. با آن می‌توانید کتاب را ترجمه کنید و هنگام مطالعه، دربارهٔ متن سؤال بپرسید.

## امکانات

- نمایش متن اصلی و ترجمه کنار هم
- ویرایش و روان‌تر کردن ترجمه
- واژه‌نامهٔ جدا برای هر کتاب
- پرسش و پاسخ دربارهٔ متن
- ذخیرهٔ کتاب‌ها، ترجمه‌ها و آخرین صفحهٔ خوانده‌شده

## نصب

پیش‌نیازها: Python 3.10، Node.js 22 و [Ollama](https://ollama.com)

</div>

```powershell
python -m pip install -r backend/requirements.txt
npm --prefix frontend install
ollama pull gemma4
```

<div dir="rtl">

## اجرا

در ویندوز، `run.bat` برنامه را باز می‌کند و `stop.bat` آن را می‌بندد. بار اول، مدل `gemma4` را از بالای صفحه انتخاب کنید.

</div>
