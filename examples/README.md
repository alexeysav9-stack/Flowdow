**English** · [Русский](README.ru.md) · [Back to setup instructions](../README.md)

# Generate five employment certificates

Sign in to Flowdow as an administrator, manager, or operator. Choose a Word template and one spreadsheet in the same language. The CSV and XLSX files contain the same records.

| Language | Word template | CSV | Excel workbook |
|---|---|---|---|
| English | [Certificate](sample_certificate_eng.docx) | [Employees](sample_employees_eng.csv) | [Employees](sample_employees_eng.xlsx) |
| Russian | [Справка](sample_certificate_ru.docx) | [Сотрудники](sample_employees_ru.csv) | [Сотрудники](sample_employees_ru.xlsx) |

## 1. Upload the template and spreadsheet

1. In **DOCX Templates**, click **Upload Template**. Choose `sample_certificate_eng.docx`, enter “Employment Certificate” as a new document type, and leave the status set to **Active**. The template page should list five variables.
2. In **Tables**, import `sample_employees_eng.csv` or `sample_employees_eng.xlsx`. Check that Flowdow detected four columns and five data rows.

## 2. Link the fields

Click **Link Fields** on the table page. Select the active template and check the suggested matches. To make your own template, use the syntax in the first column in Word paragraphs or table cells.

| Word variable | English column | Russian column |
|---|---|---|
| `{{ full_name }}` | Full Name | ФИО |
| `{{ position }}` | Position | Должность |
| `{{ department }}` | Department | Отдел |
| `{{ salary }}` | Salary | Оклад |
| `{{ current_date }}` | Leave unmapped | Leave unmapped |

Flowdow fills in the issue date automatically. Keep the salary format set to **As imported** for the sample files, which already include currency text. Click **Save Field Rules**.

![Field rules settings](../docs/screenshots/mapping-form.png)

## 3. Generate and check the documents

1. Click **Select Rows**. Select only the fifth row. Open or download a sample DOCX and check for Michael Brown and $7,500. Close the preview, if open, and choose **Select the entire data set**.
2. Check that all five documents are ready to generate. On a sample card, use **Download sample DOCX** or **Open sample DOCX** (when the editor is available). Check the substitutions and layout. Click **Create 5 documents**.
3. Download the ZIP from the batch page. It should contain five DOCX files. The first row of the English spreadsheet should produce a certificate for John Doe with a monthly salary of $9,500 and today's date.

![Review selected rows](../docs/screenshots/generation-wizard.png)

![Completed batch](../docs/screenshots/generation-batch.png)

To generate a single certificate, select just one row. You can reopen the results in **Generation History**.
