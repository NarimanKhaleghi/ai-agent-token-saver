# AI Agent Token Saver

[English](README.md) | **فارسی** · [معرفی تعاملی (GitHub Pages)](https://narimankhaleghi.github.io/ai-agent-token-saver/)

[![CI](https://github.com/NarimanKhaleghi/ai-agent-token-saver/actions/workflows/ci.yml/badge.svg)](https://github.com/NarimanKhaleghi/ai-agent-token-saver/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)](pyproject.toml)

**این را به ایجنت کدنویسی‌ات بده تا مصرف توکن خودش را بهینه کند — با نظارت و تأیید تو، و با شاهد و عدد واقعی.**

AI Agent Token Saver یک ابزار و پروتکل **خودبهینه‌سازی consent-first** برای ایجنت‌های کدنویسی است. ایجنت خودش MCPها،
اسکیل‌ها، پلاگین‌ها، instructionها، agentها و لاگ‌های مصرف خودش را اسکن می‌کند، می‌سنجد چه چیزی واقعاً توکن
مصرف می‌کند و بهینه‌سازی‌های مرحله‌به‌مرحله پیشنهاد می‌دهد. **هیچ چیزی بدون تأیید صریح تو نصب، حذف یا ویرایش
نمی‌شود** و هر تغییر backup، تست و rollback دارد.

> **خودبهینه‌ساز است، نه فقط فشرده‌ساز:** یک Skill/دستور به ایجنت می‌دهی؛ ایجنت خودش audit می‌کند، عواقب را
> توضیح می‌دهد، از تو تأیید می‌گیرد، اعمال می‌کند، کیفیت را تأیید می‌کند و اعداد واقعی را گزارش می‌دهد.

---

## چرا این ابزار؟

| اصل | معنی در عمل |
|---|---|
| **اول اجازه** | `adopt`/`scan`/`propose` فقط‌خواندنی‌اند؛ `apply-plan` فقط آیتم‌های تأییدشده را تغییر می‌دهد. |
| **حذف خاموش ممنوع** | حذف‌ها به quarantine/آرشیو می‌روند، backup دارند و با `rollback-plan` برمی‌گردند. |
| **اندازه‌گیری، نه حدس** | استفاده از لاگ/دیتابیس واقعی؛ اگر داده نبود `usage_unavailable` علامت می‌خورد و «بی‌استفاده» فرض نمی‌شود. |
| **گیت کیفیت** | تغییرات verify می‌شوند؛ نتایج A/B صادقانه (شامل نویز/شکست) گزارش می‌شوند. |
| **بدون دسترسی به کلیدها** | `auth.json`، `.env`، توکن‌ها و secrets هرگز خوانده/چاپ/کپی نمی‌شوند. |
| **قابل استفاده برای هر ایجنت** | یک CLI + یک `SKILL.md` استاندارد؛ OpenCode اتوماسیون کامل + گیت اجباری Admission در سطح permission hook؛ Claude Code و Codex hook رسمی با نصب تأییدشده به‌علاوه بهینه‌سازی فایل‌محور؛ OpenClaw/Hermes/ZCode/Zed/generic بهینه‌سازی فایل‌محور امن اسکیل/instruction — همه با backup و rollback. |
| **راهنمای مدل قوی** | Skill صریحاً می‌گوید مرحلهٔ اسکن/تحلیل/تصمیم با قوی‌ترین مدل و بالاترین reasoning انجام شود. |

---

## اثبات با عدد (اندازه‌گیری‌شده، همراه با محدودیت)

همهٔ ردیف‌ها آزمایش واقعی روی HOME موقت هستند؛ `-X%` نسبت به baseline جفت‌شده محاسبه شده و روش کامل در
[`docs/RESULTS.md`](docs/RESULTS.md) و [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md) است.

| سناریو (چیزی که واقعاً تست شد) | Baseline | نتیجهٔ AI Agent Token Saver | تغییر | کیفیت / محدودیت |
|---|---:|---:|---:|---|
| **`log_canary`** (لاگ ساختگی ۶٬۰۰۰ خطی، نیاز به dump کامل؛ مدل پولی `deepseek-v4.1-flash#low`؛ ۳ اجرای جفت) | observe: 57,884 / 58,275 / 57,835 | l1-only: 39,817 / 28,454 / 28,379 | **میانه -50.9%** (جفت‌ها: -31.2%، -51.2%، -50.9%) | پاسخ exact ۳/۳؛ یک outlier ۴ step داشت |
| **L2 چندنوبتی** (۳ نوبت، خواندن فایل ۱٬۸۰۰ خطی؛ canary در نوبت ۳؛ ۳ جفت) | ورودی نوبت ۳: ۴۴.۵–۵۰.۲k | ورودی نوبت ۳: ۱۳.۸–۱۵.۱k | **نوبت ۳: -۶۷٪ تا -۷۳٪** | ۶/۶ exact؛ مجموع end-to-end نویزی بود → **به‌عنوان پیش‌فرض promote نشد** |
| **قواعد مختصر/کد کمینه** (۲ اجرای جفت، رفع باگ `calc.py`؛ تست‌ها دست‌نخورده) | میانگین output: ۵۶۲؛ instructions: ۲٬۲۶۷ کاراکتر | میانگین output: ۳۹۴.۵؛ instructions: ۱٬۲۶۹ کاراکتر | **output -29.8%**؛ instructions **-44%** | تست‌ها ۲/۲ پاس؛ pilot کوچک جهت‌نما |
| **۱۵ تسک واقعی** (۵ تسک exact-answer در هرکدام از `opencode-hotkeys`، `research-os`، `tinyasr-obsidian-plugin`) | observe: 15/15، 211,104 ورودی کل | l1-only: 15/15، 218,078 ورودی کل | برابری (خواندن‌های کوچک، انتظار صرفه‌جویی نبود) | اثبات عدم افت کیفیت؛ ادعای صرفه‌جویی نیست |
| **Helper رایگان** | — | `system_chars=6481`، ۳ tool schema = 2074 کاراکتر | — | در خطای ۴۲۹ سهمیهٔ رایگان، **هیچ fallback پولی رخ نداد** |
| **تست‌ها/ایمنی** | — | **۷۱ تست Python + ۱۱ تست Bun** | — | privacy scan پاک؛ CI سبز |
| **پاک‌سازی context ثابت (اندازه‌گیری محلی تاریخی)** | session قدیمی 52,547 کاراکتر/request | session جدید 15,787–15,995 کاراکتر/request | **~-70% کاراکتر ثابت** | از گزارش‌های محلی؛ با `tokensaver diagnostics` دوباره بسنج |

### سناریوهای تست‌شده دقیقاً چه بودند؟

- **`log_canary`:** لاگ ساختگی ۶٬۰۰۰ خطی با دو canary دقیق؛ ایجنت باید دستور dump کامل اجرا و هر دو را برگرداند.
- **L2 multi-turn:** خواندن فایل ساختگی ۱٬۸۰۰ خطی در نوبت ۱ و پرسیدن canary وسط فایل در نوبت ۳.
- **۱۵ تسک واقعی:** استخراج/ناوبری در سه ریپوی واقعی؛ هر دو پروفایل باید جواب exact بدهند
  ([`benchmarks/real_repos.json`](benchmarks/real_repos.json)).
- **Pilot قواعد خروجی:** یک باگ کوچک در `calc.py`؛ هر دو حالت تست‌ها را پاس و فایل تست را دست‌نخورده نگه داشتند و
  مصرف خروجی/instructions مقایسه شد.

> **ادعا نمی‌کنیم:** درصد جهانی، حفظ کیفیت در همهٔ سناریوها، یا برابری نتیجهٔ log ساختگی با ریپوی واقعی. ابزارهایی
> که شاهد مستقل منفی داشتند (مثل RTK با +۷.۶٪ هزینه) رد شدند و موارد تأییدنشده خاموش ماندند.

---

## چطور کار می‌کند؟

```
SKILL.md / prompt را به ایجنت می‌دهی
        │
        ▼
[1] اسکن فقط‌خواندنی: tokensaver adopt --agent auto
    inventory: مهارت‌ها، MCP، پلاگین، instruction، agent، تنظیمات، usage
        │
        ▼
[2] پلن با شاهد: اقدام، ریسک، عاقبت، rollback، تخمین اثر
        │
        ▼
[3] تو آیتم‌های مشخص را تأیید می‌کنی (هیچ تغییر پنهانی نیست)
        │
        ▼
[4] اعمال: backup + نوشتن atomic + آرشیو quarantine
        │
        ▼
[5] verify + بنچمارک کوتاه؛ rollback در صورت افت
        │
        ▼
[6] گزارش: چه تغییر کرد، شاهد، نتیجهٔ تست، دستور rollback
```

از [`SKILL.md`](SKILL.md) شروع کن. یک prompt جهانی هم در [`integrations/README.md`](integrations/README.md) هست.

---

## شروع سریع

### بهترین راه: آدرس ریپو را به ایجنتت بده

این آدرس و متن زیر را به ایجنت بده:

> `https://raw.githubusercontent.com/NarimanKhaleghi/ai-agent-token-saver/master/SKILL.md` را بخوان و دقیقاً
> اجرا کن. اگر نیاز به کپی محلی داری، ریپو را در یک کش خصوصی clone کن و
> `sh scripts/bootstrap.sh --agent auto --json` را اجرا کن (فقط اسکن و پلن، بدون تغییر). inventory،
> شواهد مصرف، اقدامات پیشنهادی، ریسک‌ها و عواقب را نشانم بده. تا زمانی که آیتم‌های مشخصی را تأیید نکردم
> هیچ‌چیز را تغییر نده، حذف نکن یا نصب نکن. از قوی‌ترین مدل و بالاترین reasoning استفاده کن؛ بعد از اعمال
> verify کن و در صورت افت کیفیت rollback کن.

ایجنت خودش CLI را bootstrap می‌کند (فقط git و Python 3.10+، بدون pip)، اسکن فقط‌خواندنی را اجرا می‌کند،
از تو تأیید می‌گیرد و سپس اعمال/verify می‌کند. `scripts/bootstrap.sh` به‌خودی‌خود هیچ کانفیگی را تغییر نمی‌دهد.

### شروع سریع دستی

```bash
git clone https://github.com/NarimanKhaleghi/ai-agent-token-saver.git
cd ai-agent-token-saver

python3 -m tokensaver adapters detect
python3 -m tokensaver adopt --agent auto --days 14 --tier 2
python3 -m tokensaver approve-plan <plan.json> --items <id1,id2>
python3 -m tokensaver apply-plan <plan.json> --yes
python3 -m tokensaver verify-plan <plan.json> --json
python3 -m tokensaver rollback-plan <plan.json> --yes
```

نصب اختیاری CLI: `pipx install .` (دستورهای `tokensaver` و `ai-agent-token-saver`؛ Python 3.10+؛ فقط stdlib).
برای OpenCode نصب‌کنندهٔ پروفایل هم موجود است:

```bash
python3 install.py --profile observe          # فقط diff
python3 install.py --profile conservative --yes
python3 install.py --profile balanced --yes
```

---

## چه چیزهایی را بهینه می‌کند؟

| لایه | کار | محل |
|---|---|---|
| **خروجی** | قواعد concise + کد کمینه/برنامه‌ریزی؛ حفظ کد/خطا/تست/امنیت | instruction پروفایل OpenCode |
| **خروجی ابزار (L1)** | فشرده‌سازی برگشت‌پذیر خروجی بزرگ shell/execute/read/webfetch؛ محافظت کد/JSON/diff/YAML؛ ذخیرهٔ اصل با SHA-256 | پلاگین OpenCode |
| **تاریخچه (L2)** | جایگزینی قطعی tool-resultهای قدیمی (opt-in؛ ریسک cache مستند) | پلاگین OpenCode |
| **context/compaction** | keep/buffer و tool_output؛ audit ثابت‌ها؛ inventory اسکیل/MCP | پروفایل‌های OpenCode |
| **اسکیل‌ها** | هزینهٔ description در هر step و body پس از load؛ بررسی بی‌استفاده/تکراری؛ کوتاه‌سازی با تأیید | `skills audit` و planner |
| **MCP/قابلیت‌ها** | catalog سبک، MCP موقت stdio، Admission Gate و policy allowlist | `capabilities` و `admission` |
| **هزینه/کش** | تخمین هزینه با قیمت کاتالوگ و multiplier، تفکیک cache و breaker fail-closed | `bench`، `diagnostics`، `models` |
| **تأیید کیفیت** | تست‌های واحد/یکپارچه، privacy scan، بنچمارک ایزوله، A/B جفت‌شده و rollback | `tests/`، `bench`، `verify-plan` |

### سطوح بهینه‌سازی

| Tier | محدوده | امنیت |
|---|---|---|
| **0** | فقط اسکن/گزارش | بدون تغییر |
| **1** | قواعد خروجی، `update: notify`، پیش‌فرض‌های context-safe | بدون حذف |
| **2** | بهینه‌سازی اسکیل، بررسی MCP، lazy/quarantine با تأیید | backup + rollback؛ unknown ≠ unused |
| **3** | L1/L2 برگشت‌پذیر، cache/compaction، policy allowlist، helper | نوشتن adapter + گیت بنچمارک |
| **4** | آستانه‌های تهاجمی/ابزار آزمایشی | فقط A/B ایزوله + تأیید صریح؛ پیش‌فرض خاموش |

---

## ایجنت‌های پشتیبانی‌شده

| ایجنت | تشخیص | شاهد مصرف | اعمال | وضعیت |
|---|---|---|---|---|
| **OpenCode** | config/data dirs | SQLite session/tool DB | اعمال کامل + rollback + policy | **کامل (تست‌شده)** |
| **Claude Code** | `~/.claude`، `CLAUDE_CONFIG_DIR`، `~/.claude.json` | JSONL transcript در صورت وجود | نوشتن فایل‌محور + نصب hook تأییدشدهٔ `PreToolUse` (Admission) و `PostToolUse` (کاهش stdout بزرگ Bash با `updatedToolOutput`) با backup/rollback | تست پروتکل با `sh -c` واقعی + fixture apply/rollback (باینری `claude` نصب نبود) |
| **Codex CLI** | `~/.codex`، `CODEX_HOME` | JSONL logs در صورت وجود | نوشتن فایل‌محور + hook `PreToolUse` در `hooks.json` (نیازمند تأیید trust در خود Codex؛ هرگز bypass نمی‌شود) | تست پروتکل + apply/rollback (باینری `codex` نصب نبود) |
| **OpenClaw / Hermes / ZCode / Zed** | env/مسیر یا `--root` | JSONL logs در صورت وجود | بهینه‌سازی فایل‌محور اسکیل/instruction با backup/rollback؛ MCP مشاوره‌ای | تست apply/rollback fixture برای OpenClaw + discovery |
| **Generic** | `--root PATH` | در صورت وجود log | بهینه‌سازی فایل‌محور اسکیل/instruction با backup/rollback | همیشه |

**شفافیت:** همهٔ adapterها نوشتن فایل‌محور ایمن (کوتاه‌کردن description و بلوک instruction با backup/rollback) دارند.
در Claude Code می‌توان hookهای `PreToolUse` (جلوگیری از ساخت/خواندن مستقیم اسکیل تأییدنشده) و `PostToolUse`
کوتاه‌کردن stdout بزرگ Bash (با حفظ شکل دقیق خروجی و ذخیرهٔ byte-exact در store) را در `settings.json` با تأیید نصب کرد؛
برای Codex فقط hook `PreToolUse` در `hooks.json` و فقط پس از trust کاربر در `/hooks` فعال می‌شود. چون باینری‌های `claude`
و `codex` روی سیستم ساخت نصب نبودند، پروتکل hookها با اجرای واقعی `sh -c` طبق schema رسمی تست شده است؛ در مقابل گیت
Admission روی OpenCode روی **سرور واقعی ایزوله OpenCode** تست شده و حتی با `permissions: allow *` فایل اسکیل
تأییدنشده را `deny` کرده در حالی که اسکیل تأییدشدهٔ سالم و `tokensaver admit` مجاز ماندند. اسکیل‌های پروژه‌ای فقط با
`admit --scope project --project DIR` و بر اساس مسیر+hash تأیید می‌شوند و guard هر ۲ دقیقه اسکیل تأییدنشده یا
دستکاری‌شده را به archive قابل بازیابی منتقل می‌کند. ویرایش MCP در سایر ایجنت‌ها مشاوره‌ای/fail-closed است.

## نتایج واقعی اندازه‌گیری‌شده

همهٔ اعداد از اجراهای paired ایزوله هستند؛ روش و گزارش کامل در [`docs/RESULTS.md`](docs/RESULTS.md)،
[`docs/BENCHMARKS.md`](docs/BENCHMARKS.md) و گزارش‌های محلی موجود است.

- **`log_canary` (paid `deepseek-v4.1-flash#low`، ۳ اجرای جفت‌شده):** observe ~۵۷.۹k پایدار؛ میانهٔ l1-only
  **۲۸.۴k (~-۵۰.۹٪)**؛ دو جفت ~۵۱٪ و یک outlier ۴-step ~۳۱٪؛ همه exact.
- **L2 چندنوبتی (۳ جفت):** turn سوم **-۶۷٪ تا -۷۳٪** با بازیابی exact، ولی مجموع end-to-end نویزی بود؛
  **به‌عنوان پیش‌فرض عمومی promote نشد**.
- **A/B قواعد خروجی (۲ جفت، تسک رفع باگ):** همهٔ تست‌ها پاس، تست‌ها دست‌نخورده؛ میانگین output توکن‌ها
  **۵۶۲ → ۳۹۴.۵ (~-۳۰٪)**؛ فایل instructions از **۲۲۶۷ به ۱۲۶۹ کاراکتر**. (pilot کوچک؛ جهت‌نما.)
- **مجموعهٔ ۱۵ تسک واقعی روی ۳ ریپو:** **۱۵/۱۵ پاس** در observe و l1-only؛ ۲۱۱٬۱۰۴ vs ۲۱۸٬۰۷۸ توکن
  (تسک‌های QA کوچک L1 را فعال نمی‌کنند؛ تست برابری کیفیت).
- **Helper:** `system_chars=6481`، ۳ tool schema (۲۰۷۴ کاراکتر)؛ در خطای ۴۲۹ سهمیهٔ رایگان، **هیچ fallback
  پولی رخ نداد**.
- **تست‌ها:** ۷۱ تست Python + ۱۱ تست Bun؛ privacy scan پاک؛ CI سبز.

ادعا نمی‌کنیم: درصد جهانی، حفظ کیفیت در همهٔ تسک‌ها، یا برابری نتیجهٔ log ساختگی با ریپوی واقعی. ادعاهای
vendor جدا برچسب می‌خورند؛ RTK با بنچمارک مستقل رد شد (+۷.۶٪ هزینه) و ابزارهای بیرونی بدون برد خالص فعال نشدند.

---

## گاردریل‌ها

- `adopt`/`scan`/`propose` هرگز config را تغییر نمی‌دهند.
- `apply-plan` آیتم‌های تأییدنشده را رد می‌کند، adapter ناشناخته/غیرقابل‌نوشتن را fail می‌کند و پلن دست‌خورده
  (hash نامعتبر) را نمی‌پذیرد.
- **Backup پیش از هر نوشتن (یا عدم نوشتن اگر backup شکست بخورد):** اسنپ‌شات خصوصی `0700/0600` با `manifest.json`،
  سایدکار `manifest.json.sha256` و hash تک‌فایل/درخت شامل config، runtime و رجیستری Admission؛ اعتبارسنجی JSONC قبل از جایگزینی.
- **اجازهٔ صریح پیش از هر تغییر:** اسکن/پلن فقط‌خواندنی؛ `apply-plan` نیازمند `--yes` و تأیید item ID است؛ `approve-plan --all`
  هم `--yes` می‌خواهد و **rollback اسنپ‌شات (`tokensaver rollback`، `./rollback.sh`، `scripts/rollback.py`) به‌طور پیش‌فرض فقط preview است و بدون `--yes` هیچ بایتی نمی‌نویسد.**
- **بازگشت بی‌خطر و قابل برگشت برای خودش:** قبل از لمس فایل‌ها همهٔ hashها بررسی می‌شوند؛ یک «بکاپ ایمنی پیش از rollback»
  گرفته می‌شود که خودش هم قابل rollback است؛ پوشه‌ها `merge` می‌شوند نه `rmtree` (فایل‌های جدیدی که بعد از بکاپ ساخته‌اید حذف نمی‌شوند).
  در `rollback-plan --yes` اگر فایلی را بعد از اعمال ویرایش کرده باشید، بدون `--force` جایگزین نمی‌شود و حتی با `--force` نسخهٔ فعلی شما
  اول در `rollback-safety/` ذخیره می‌شود. آرشیوهای guard هم با `tokensaver guard --restore <path> --yes` (بدون overwrite مقصد و با بررسی hash) بازیابی می‌شوند.
- **لاگ audit بدون secret:** لاگ append-only در `<data>/logs/audit.jsonl` (سطح دسترسی `0600`) که محتوای فایل و کلیدهای secret/token را ثبت نمی‌کند؛ جزئیات کامل در `docs/ROLLBACK.md`.
- گزارش‌ها در مسیر خصوصی 0700/0600 ذخیره می‌شوند و رازها هرگز خوانده نمی‌شوند.
- Skill صریحاً می‌گوید: اول بپرس، در خطا توقف کن، شاهد را برچسب بزن، عدد بی‌شاهد نگو، و برای تحلیل/تصمیم از
  قوی‌ترین مدل و بالاترین reasoning استفاده کن.

---

## جزئیات پلاگین OpenCode

- **L1:** فشرده‌سازی برگشت‌پذیر output بزرگ غیرکد برای `shell`/`execute`/`read`/`webfetch`؛ ذخیرهٔ اتمیک و
  تأیید SHA-256 اصل قبل از pointer؛ retention.
- **L2:** pointer قطعی برای tool-resultهای قدیمی (opt-in + ریسک cache).
- **Privacy gate:** برای helperهای رایگان/عمومی، بسته‌های حاوی secret/مسیر خصوصی/email/کد/دیتای مبهم با
  refusal امن جایگزین می‌شوند؛ tool-resultهای عمومی خود helper دوباره بلاک نمی‌شوند.
- **Admission Gate:** quarantine، اسکن امنیتی/لایسنس، اندازه‌گیری footprint، بررسی اختیاری مدل قوی با کش،
  sandbox probe برای MCP/plugin، و policy allowlist (`mcp.use`/`skill.use`/`plugin.use`).
- **Lazy capabilities:** جستجوی سبک اسکیل + نمایش on-demand + MCP stdio موقت (`list/inspect/call`).
- **هزینه:** `bench`/`diagnostics` قیمت تخمینی دلاری با multiplier و تفکیک cache/output/reasoning می‌دهند.
- **ایمنی:** backup، uninstall مدیریت‌شده، tombstone guard، update checker، `doctor`، پنل فقط‌خواندنی، rollback.

پروفایل‌ها: `observe`، `conservative`، `balanced`، `lab`، `l1-only`، `l2-only`.

---

## CLI (خلاصه)

```bash
tokensaver adopt --agent auto --tier 2
tokensaver scan --json
tokensaver propose --agent opencode --tier 2
tokensaver approve-plan <plan> --items id1,id2
tokensaver apply-plan <plan> --yes
tokensaver verify-plan <plan> --json
tokensaver rollback-plan <plan> --yes
tokensaver skills audit [--json]
tokensaver adapters detect
tokensaver admission status|sync-policies
tokensaver admit skill <path> [--yes]
tokensaver capabilities search "<need>"
tokensaver capabilities mcp-list --command "..."
tokensaver doctor
tokensaver bench --task log_canary --model ... --profile observe,l1-only
tokensaver bench --task real_repo_suite --manifest benchmarks/real_repos.json --repo ...
```

دستورهای چرخهٔ OpenCode: `status`, `quota`, `audit`, `diagnostics`, `backup`, `rollback`, `validate`, `install`,
`apply-local`, `uninstall`, `repair`, `freepool`, `models`, `bench`, `bypass`, `guard`, `admission`,
`capabilities`, `upgrade-opencode`, `tune`, `panel`, `updates`.

---

## تست و توسعه

```bash
python3 -m unittest discover -s tests -v     # ۵۷ تست
(cd plugin && bun test ../tests/plugin_probe.test.ts)  # ۹ تست
python3 scripts/check_privacy.py .
```

CI شامل تست‌های واحد، privacy scan، اعتبارسنجی پروفایل، تست Bun پلاگین و چرخهٔ نصب/حذف روی HOME موقت است.
مستندات معماری/پژوهش/نتایج: [`ARCHITECTURE.md`](ARCHITECTURE.md)، [`docs/RESEARCH.md`](docs/RESEARCH.md)،
[`docs/RESULTS.md`](docs/RESULTS.md)، [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md).

## محدودیت‌ها / موارد عمداً غیرفعال

- OpenCode اتوماسیون کامل دارد؛ سایر adapterها نوشتن فایل‌محور اسکیل/instruction را با backup/rollback دارند و ویرایش MCP آن‌ها مشاوره‌ای است.
- `warming` و تغییر `compaction.background`/مدل compaction بدون TTL provider و شاهد paired فعال نشده‌اند.
- ابزارهای بیرونی (RTK، Headroom، DCP، SuperCompress و ...) زنده فعال نیستند؛ تست‌ها/دلایل در docs ثبت شده.
- Admission برای MCPهای remote/auth-dependent تا زمان sandbox probe در `pending` می‌ماند.

## مجوز

MIT © Nariman Khaleghi — [`LICENSE`](LICENSE)
