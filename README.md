# Excel to Text to SQL

Convert Excel workbooks into a SQLite database and query the data using either raw SQL or natural language.

## How It Works

The project is split into three runtime layers:

1. **Excel ingestion and SQL loading** (`excel_to_sql.py`)
2. **Natural language to SQL chatbot** (`chatbot.py`)
3. **HTTP API wrapper** (`api.py`)

### 1) Excel ingestion (`excel_to_sql.py`)

`convert_excel_to_sql(excel_path, db_path)` is the main orchestration function.

It performs the following steps:

1. Reads all sheets from the Excel file with `pandas.read_excel(..., sheet_name=None)`.
2. Cleans each DataFrame:
   - drops fully empty rows/columns
   - sanitizes column names to SQL-safe lowercase names
   - resolves duplicate columns with numeric suffixes
   - attempts numeric and datetime type inference
   - trims string fields and normalizes missing string values
3. Sanitizes each sheet name into a SQL-safe table name.
4. Writes each cleaned sheet into SQLite via `DataFrame.to_sql(...)` using chunked multi-row inserts.
5. Logs per-table schema and row counts.

Result: each Excel sheet becomes one SQL table in `excel_data.db` (or your provided DB path).

### 2) Chatbot query engine (`chatbot.py`)

`SQLChatbot` opens the SQLite DB and discovers schema automatically:

- all non-system tables
- table columns/types
- sample rows and row counts

When a user sends a query:

1. If input starts with `SELECT`, it is treated as direct SQL.
2. Otherwise, the text is preprocessed:
   - optional spell correction (SymSpell)
   - fuzzy keyword matching (`fuzzywuzzy`) against extracted text content from relevant columns
3. A schema-aware prompt is built and sent to Together AI (`/v1/chat/completions`) to generate SQL.
4. Generated output is cleaned to extract SQL only (strips reasoning tags, code fences, extra text).
5. SQL is validated before execution:
   - must start with a valid SQL keyword
   - `SELECT` must contain `FROM`
   - must reference known tables
   - rejects suspicious non-SQL artifacts
6. Query runs on SQLite and returns `columns + rows`.

Special case: prompts asking for **unique skills** trigger post-processing to split/clean/deduplicate skill values.

### 3) API layer (`api.py`)

FastAPI endpoints:

- `POST /upload-excel`
  - accepts `.xlsx` or `.xls`
  - stores file in `uploads/`
  - converts workbook to SQLite
  - initializes global chatbot instance
- `POST /query`
  - input: `{ "query": "..." }`
  - supports SQL and natural language
- `GET /schema`
  - returns discovered schema metadata
- `GET /tables`
  - returns available table names

On shutdown, the API closes DB connections cleanly.

## Setup

Use the provided setup script:

```bash
./setup_env.sh
```

This creates a virtual environment, installs dependencies, downloads the SymSpell dictionary, and creates `equine_dict.txt`.

## Run

```bash
source ./chatbot_env/bin/activate
export TOGETHER_API_KEY="your_together_api_key"
uvicorn api:app --host 0.0.0.0 --port 8000
```

## Notes

- SQLite DB file defaults to `excel_data.db`.
- Logs are written to:
  - `excel_to_sql.log`
  - `chatbot.log`
  - `api.log`
- Query-debug traces are written to `debug_queries_<uuid>.txt`.
