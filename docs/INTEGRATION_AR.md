# دمج الإصدار 0.4.0

هذه الحزمة Overlay وليست تطبيقًا مستقلًا. استهدف بها مجلد المحرك الصحيح داخل مستودع Continuum.

1. خذ نسخة احتياطية كاملة من المستودع وسجّل Git commit الحالي.
2. فك ضغط الحزمة خارج مجلد الإنتاج أولًا.
3. افتح PowerShell داخل جذر الحزمة وشغّل:

```powershell
.\apply_overlay.ps1 -RepositoryRoot "D:\path\to\continuum\engine"
```

4. داخل مجلد `engine` شغّل:

```powershell
python -m pytest -q tests/engineering_platform
```

5. شغّل اختبارات المستودع الكامل وSmoke على ملفات CAD/BIM/Survey حقيقية.
6. لا تعتمد BIM/IFC/IDS/BCF/COBie حتى تثبّت إضافاتها الاختيارية بإصدارات محددة وتنجح اختبارات golden files وround-trip.
7. لا تشغّل FEM أو QTO في تدفق تسليم/تصميم رسمي قبل المقارنة مع محلل مستقل وقواعد المشروع ومراجعتهما من مهندس مختص.

السكريبت ينشئ نسخة احتياطية من مجلدي `continuum_mcp/engineering_platform` و`tests/engineering_platform` قبل الاستبدال. لا يشغّل التطبيق ولا يغير قاعدة بيانات الإنتاج ولا ينفذ Git commit/push.
