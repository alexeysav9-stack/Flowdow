**🌐 Language:** **🇬🇧 English** · [🇷🇺 Русский](README.ru.md) | [⬅️ Root README](../README.md)

# Flowdow Demo & Sample Files

This directory provides pre-configured sample files allowing you to test Flowdow's complete document automation pipeline in under 60 seconds.

---

## 📁 Included Files

### 🇬🇧 English Samples (ENG)
1. **`sample_certificate_eng.docx`** (also mirrored as `sample_certificate_en.docx`):
   - Certificate of Employment template labeled **CERTIFICATE OF EMPLOYMENT (ENG)**.
   - Placeholders: `{{ full_name }}`, `{{ position }}`, `{{ department }}`, `{{ salary }}`, `{{ current_date }}`.
2. **`sample_employees_eng.csv`** (and `sample_employees_en.csv`):
   - English employee dataset with columns: `Full Name`, `Position`, `Department`, `Salary`.
3. **`sample_employees_eng.xlsx`** (and `sample_employees_en.xlsx`):
   - Excel workbook with sheet `Employees (ENG)` matching the English dataset.

### 🇷🇺 Russian Samples (RU)
1. **`sample_certificate_ru.docx`** (and default `sample_certificate.docx`):
   - Template labeled **СПРАВКА С МЕСТА РАБОТЫ (RU)**.
   - Placeholders: `{{ full_name }}`, `{{ position }}`, `{{ department }}`, `{{ salary }}`, `{{ current_date }}`.
2. **`sample_employees_ru.csv`** (and default `sample_employees.csv`):
   - Russian dataset with columns: `ФИО`, `Должность`, `Отдел`, `Оклад`.
3. **`sample_employees_ru.xlsx`** (and default `sample_employees.xlsx`):
   - Excel workbook with sheet `Сотрудники (RU)` matching the Russian dataset.

---

## ⚡ 60-Second Walkthrough Guide

Launch Flowdow using **any** method:
- Windows installer **[`Flowdow-Setup.exe`](https://github.com/alexeysav9-stack/Flowdow/releases/latest)** ➔ open **Flowdow** from Start Menu / Desktop and click **Open Flowdow**;
- Or double-click [`Flowdow-GUI.bat`](../Flowdow-GUI.bat) in the repository;
- Or run `docker compose up -d` and open **http://localhost:8000**.

Then follow these steps:

1. **Log in (or complete `/setup/` on first run):**
   - Sign in with your administrator or operator account.
2. **Create a Document Type:**
   - Navigate to **Document Types** ➔ **New Document Type** (e.g., `Employment Certificate`), click **Save**.
3. **Upload Template:**
   - Click **Upload Template**, choose **`examples/sample_certificate_eng.docx`**.
   - Flowdow automatically extracts `full_name`, `position`, `department`, `salary`, and `current_date`.
   - Set template status to **Active**.
4. **Upload Data Source:**
   - Navigate to **Data Sources** ➔ **Import Data Source**.
   - Select **`examples/sample_employees_eng.csv`** (or **`.xlsx`**), click **Upload & Ingest**.
5. **Create Mapping Configuration:**
   - Navigate to **Mappings** ➔ **Create Mapping**.
   - Map variables:
     - `full_name` ➔ `Full Name` (Required)
     - `position` ➔ `Position` (Required)
     - `department` ➔ `Department`
     - `salary` ➔ `Salary`
     - `current_date` ➔ `_system:current_date` (Auto-filled with today's date)
   - Click **Save & Validate**.
6. **Generate & Download:**
   - Go to **Generate** ➔ **New Generation Batch**, select the mapping, choose **Generate for All Records**, and click **Start Generation**.
   - Download the ready ZIP package of personalized `.docx` files and review execution status in **History**.
