#!/usr/bin/env python3
"""
SQL Chatbot module for generating and executing SQL queries
"""

import requests
import json
import time
import re
from datetime import datetime
import sqlite3
import string
import uuid
import os
import logging
try:
    from fuzzywuzzy import process
    from symspellpy import SymSpell, Verbosity
except ImportError as e:
    logging.error(f"Missing dependency: {e}. Please install 'fuzzywuzzy', 'python-Levenshtein', and 'symspellpy'.")
    raise

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('chatbot.log'),
        logging.StreamHandler()
    ]
)

logger = logging.getLogger(__name__)

# Configuration
TOGETHER_API_KEY = os.getenv("TOGETHER_API_KEY")
TOGETHER_API_URL = "https://api.together.xyz/v1/chat/completions"
MODEL_NAME = "deepseek-ai/DeepSeek-R1-Distill-Llama-70B-free"
DEBUG_LOG_PATH = f"debug_queries_{uuid.uuid4().hex}.txt"

class SQLChatbot:
    def __init__(self, db_path: str):
        self.db_path = db_path
        self.schema_info, self.tables = self.discover_database_schema()
        self.selected_tables = self.tables.copy() if self.tables else []
        self.conn = self.connect_to_db()
        self.chat_history = []
        self.text_content_cache = self.extract_text_content()

    def discover_database_schema(self):
        """Discover all tables and their schemas in the database."""
        logger.info(f"Discovering schema for database: {self.db_path}")
        try:
            conn = sqlite3.connect(self.db_path, timeout=10)
            cursor = conn.cursor()
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%';")
            tables = [table[0] for table in cursor.fetchall()]
            if not tables:
                logger.error("No user tables found in database")
                conn.close()
                return None, []
            schema_info = {}
            for table_name in tables:
                logger.info(f"Analyzing table: {table_name}")
                cursor.execute(f"PRAGMA table_info({table_name});")
                columns = cursor.fetchall()
                cursor.execute(f"SELECT * FROM {table_name} LIMIT 3;")
                sample_rows = cursor.fetchall()
                cursor.execute(f"SELECT COUNT(*) FROM {table_name};")
                row_count = cursor.fetchone()[0]
                schema_info[table_name] = {
                    'columns': [
                        {
                            'name': col[1],
                            'type': col[2],
                            'not_null': bool(col[3]),
                            'default_value': col[4],
                            'primary_key': bool(col[5])
                        } for col in columns
                    ],
                    'sample_data': sample_rows,
                    'row_count': row_count,
                    'column_names': [col[1] for col in columns]
                }
                logger.info(f"Table {table_name}: {len(columns)} columns, {row_count} rows")
            conn.close()
            logger.info(f"Successfully discovered {len(tables)} tables")
            return schema_info, tables
        except sqlite3.Error as e:
            logger.error(f"Error discovering schema: {e}")
            return None, []

    def format_schema_for_prompt(self, table_filter=None):
        """Format schema for the AI prompt."""
        schema_text = "Database Schema:\n"
        tables_to_show = table_filter or self.schema_info.keys()
        for table_name in tables_to_show:
            if table_name not in self.schema_info:
                continue
            table_info = self.schema_info[table_name]
            schema_text += f"\nTable: {table_name} ({table_info['row_count']} rows)\nColumns:\n"
            for col in table_info['columns']:
                pk_marker = " (PRIMARY KEY)" if col['primary_key'] else ""
                null_marker = " NOT NULL" if col['not_null'] else ""
                schema_text += f"  - {col['name']}: {col['type']}{pk_marker}{null_marker}\n"
            if table_info['sample_data']:
                schema_text += f"Sample data preview: {len(table_info['sample_data'])} rows available\n"
        return schema_text

    def get_table_list_for_prompt(self):
        """Create a formatted list of available tables."""
        return f"Available tables: {', '.join(self.tables)}"

    def clean_and_spellcheck(self, text):
        """Tokenize and spell-correct text, handling multi-word phrases."""
        sym_spell = SymSpell(max_dictionary_edit_distance=2, prefix_length=7)
        dict_loaded = False
        try:
            dict_path = os.path.join(os.path.dirname(__file__), 'frequency_dictionary_en_82_765.txt')
            if os.path.exists(dict_path):
                sym_spell.load_dictionary(dict_path, term_index=0, count_index=1, separator=" ")
                dict_loaded = True
            else:
                logger.warning("SymSpell dictionary not found. Skipping spell-checking.")
        except Exception as e:
            logger.warning(f"Failed to load SymSpell dictionary: {e}. Skipping spell-checking.")
        
        custom_dict_path = os.path.join(os.path.dirname(__file__), 'equine_dict.txt')
        if os.path.exists(custom_dict_path):
            with open(custom_dict_path, 'r', encoding='utf-8') as f:
                for line in f:
                    word = line.strip().lower()
                    if word:
                        sym_spell.create_dictionary_entry(word, 1000)
        
        if not dict_loaded:
            return text
        
        words = text.split()
        corrected_words = []
        for word in words:
            suggestions = sym_spell.lookup(word.lower(), Verbosity.CLOSEST, max_edit_distance=2)
            corrected = suggestions[0].term if suggestions else word.lower()
            corrected_words.append(corrected)
        
        corrected_text = ' '.join(corrected_words)
        if corrected_text.lower() != text.lower():
            logger.info(f"Spell-check: '{text}' -> '{corrected_text}'")
            with open(DEBUG_LOG_PATH, "a", encoding="utf-8") as f:
                f.write(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] Spell-check: '{text}' -> '{corrected_text}'\n")
        
        return corrected_text

    def fuzzy_match_keywords(self, keywords, items, threshold=85):
        """Fuzzy match keywords against items with a score threshold."""
        matched_items = set()
        for kw in keywords:
            for item in items:
                if kw.lower() in item.lower().split():
                    matched_items.add(item)
            result = process.extractOne(kw, items, score_cutoff=threshold)
            if result:
                matched_items.add(result[0])
        return list(matched_items)

    def extract_text_content(self):
        """Extract unique text content (e.g., skills, languages) from specified tables."""
        text_content = set()
        stop_phrases = {'to', 'in', 'for', 'with', 'of', 'on', 'at', 'by', 'the', 'held', 'helped', 'assisted', 'managed'}
        
        for table_name in self.selected_tables:
            table_info = self.schema_info[table_name]
            text_columns = [col for col in table_info['column_names'] if any(kw in col.lower() for kw in ['skill', 'language', 'jobposition'])]
            
            if not text_columns:
                continue
            
            try:
                cursor = self.conn.cursor()
                query = f"SELECT {', '.join(text_columns)} FROM {table_name};"
                cursor.execute(query)
                rows = cursor.fetchall()
                
                for row in rows:
                    for value in row:
                        if not value:
                            continue
                        if isinstance(value, str):
                            try:
                                parsed = json.loads(value)
                                items = parsed if isinstance(parsed, list) else re.split(r'[,;•\-]', value)
                            except json.JSONDecodeError:
                                items = re.split(r'[,;•\-]', value)
                        elif isinstance(value, list):
                            items = value
                        else:
                            continue
                        
                        for item in items:
                            if not item or not isinstance(item, str):
                                continue
                            cleaned = ' '.join(word for word in item.lower().strip().split() if word not in stop_phrases)
                            if cleaned and len(cleaned) > 2:
                                text_content.add(cleaned)
                
                cursor.close()
            except sqlite3.Error as e:
                logger.error(f"Error extracting text from {table_name}: {e}")
        
        return list(text_content)

    def extract_unique_skills(self, rows, col_names, column_name):
        """Extract individual unique skills from a column containing delimited or JSON data."""
        unique_skills = set()
        stop_phrases = {'to', 'in', 'for', 'with', 'of', 'on', 'at', 'by', 'the', 'held', 'helped', 'assisted', 'managed'}
        lower_names = [name.lower() for name in col_names]
        if column_name.lower() not in lower_names:
            return []
        value_index = lower_names.index(column_name.lower())

        for row in rows:
            if value_index >= len(row):
                continue
            value = row[value_index]
            if not value:
                continue
            if isinstance(value, str):
                try:
                    parsed = json.loads(value)
                    items = parsed if isinstance(parsed, list) else re.split(r'[,;•\-]', value)
                except json.JSONDecodeError:
                    items = re.split(r'[,;•\-]', value)
            elif isinstance(value, list):
                items = value
            else:
                continue
            
            for item in items:
                if not item or not isinstance(item, str):
                    continue
                cleaned = ' '.join(word for word in item.strip().split() if word.lower() not in stop_phrases)
                if cleaned and len(cleaned) > 2:
                    unique_skills.add(cleaned)
        
        return sorted(list(unique_skills), key=str.lower)

    def extract_sql_query(self, raw_response):
        """Extract SQL query from AI response."""
        logger.info(f"Extracting SQL from response (length: {len(raw_response)})")
        cleaned = re.sub(r'<think>.*?</think>\s*', '', raw_response, flags=re.DOTALL)
        cleaned = re.sub(r'<[^>]+>.*?</[^>]+>', '', cleaned, flags=re.DOTALL)
        cleaned = re.sub(r'```(?:sql)?\s*(.*?)\s*```', r'\1', cleaned, flags=re.DOTALL)
        
        sql_keywords = ['SELECT', 'INSERT', 'UPDATE', 'DELETE', 'CREATE', 'DROP', 'ALTER']
        for keyword in sql_keywords:
            pattern = rf'\b{keyword}\b.*?;'
            match = re.search(pattern, cleaned, re.IGNORECASE | re.DOTALL)
            if match:
                query = match.group(0).strip()
                logger.info(f"Found SQL with semicolon: '{query}'")
                return query
        
        for keyword in sql_keywords:
            pattern = rf'\b{keyword}\b.*'
            match = re.search(pattern, cleaned, re.IGNORECASE | re.DOTALL)
            if match:
                query = match.group(0).strip()
                endings = ['\n\n', '  ', '\r\n', '\r']
                for ending in endings:
                    if ending in query:
                        query = query.split(ending)[0]
                if not query.endswith(';'):
                    query += ';'
                logger.info(f"Found SQL without semicolon, added it: '{query}'")
                return query
        
        sql_patterns = [
            r'(?:query|sql)\s*:\s*(SELECT.*?)(?:\n|$)',
            r'(SELECT\s+[\w\s,*]+\s+FROM\s+\w+.*?)(?:\n|$)',
        ]
        for pattern in sql_patterns:
            match = re.search(pattern, cleaned, re.IGNORECASE | re.DOTALL)
            if match:
                query = match.group(1).strip()
                if not query.endswith(';'):
                    query += ';'
                logger.info(f"Found SQL using pattern: '{query}'")
                return query
        
        final_cleaned = cleaned.strip()
        if final_cleaned and not final_cleaned.endswith(';'):
            final_cleaned += ';'
        logger.info(f"No SQL patterns found, returning cleaned text: '{final_cleaned}'")
        return final_cleaned

    def validate_sql_query(self, query):
        """Validate SQL query for the current database."""
        if not query or not query.strip():
            return False, "Empty query"
        query = query.strip()
        sql_keywords = ['SELECT', 'INSERT', 'UPDATE', 'DELETE', 'CREATE', 'DROP', 'ALTER']
        if not any(query.upper().startswith(keyword) for keyword in sql_keywords):
            return False, f"Query doesn't start with a valid SQL keyword. Starts with: '{query[:30]}...'"
        if query.upper().startswith('SELECT') and 'FROM' not in query.upper():
            return False, "SELECT query missing FROM clause"
        query_upper = query.upper()
        table_referenced = any(table.upper() in query_upper for table in (self.selected_tables or self.tables))
        if not table_referenced:
            return False, f"Query doesn't reference any available tables: {', '.join(self.selected_tables or self.tables)}"
        suspicious_patterns = [r'<\w+>', r'think', r'explanation', r'the user']
        for pattern in suspicious_patterns:
            if re.search(pattern, query, re.IGNORECASE):
                return False, f"Query contains suspicious content: {pattern}"
        return True, "Valid SQL query"

    def clean_and_validate_query(self, raw_query):
        """Extract, clean, and validate SQL query."""
        extracted_query = self.extract_sql_query(raw_query)
        extracted_query = " ".join(extracted_query.strip().split())
        extracted_query = ''.join(c for c in extracted_query if c in string.printable)
        return extracted_query, *self.validate_sql_query(extracted_query)

    def connect_to_db(self):
        """Connect to SQLite database."""
        try:
            conn = sqlite3.connect(self.db_path, timeout=10)
            logger.info(f"Connected to database: {self.db_path}")
            return conn
        except sqlite3.Error as e:
            logger.error(f"Failed to connect to DB: {e}")
            return None

    def diagnose_database(self):
        """Run comprehensive database diagnostics."""
        logger.info("Running comprehensive database diagnostics...")
        if not os.path.exists(self.db_path):
            logger.error(f"Database file does not exist at {self.db_path}")
            return False
        logger.info(f"Database file found, size: {os.path.getsize(self.db_path)} bytes")
        try:
            conn = sqlite3.connect(self.db_path, timeout=10)
            cursor = conn.cursor()
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%';")
            tables = [table[0] for table in cursor.fetchall()]
            logger.info(f"Found {len(tables)} tables: {tables}")
            if not tables:
                logger.error("No user tables found in database")
                conn.close()
                return False
            for table_name in tables:
                logger.info(f"Analyzing table: {table_name}")
                cursor.execute(f"PRAGMA table_info({table_name});")
                schema = cursor.fetchall()
                logger.info(f"Table columns: {[col[1] for col in schema]}")
                cursor.execute(f"SELECT COUNT(*) FROM {table_name};")
                count = cursor.fetchone()[0]
                logger.info(f"Total records: {count}")
                if count == 0:
                    logger.warning(f"Table {table_name} is empty (0 records)")
                else:
                    cursor.execute(f"SELECT * FROM {table_name} LIMIT 2;")
                    rows = cursor.fetchall()
                    col_names = [desc[0] for desc in cursor.description]
                    logger.info(f"Sample data: {rows}")
            conn.close()
            logger.info("Database diagnostics completed successfully")
            return True
        except sqlite3.Error as e:
            logger.error(f"SQLite Error: {e}")
            return False
        except Exception as e:
            logger.error(f"General Error: {e}")
            return False

    def build_prompt(self, user_prompt, matched_keywords=None, error_message=None):
        """Build AI prompt with schema and fuzzy-matched keywords."""
        tables_to_use = self.selected_tables or self.tables
        schema_text = self.format_schema_for_prompt(tables_to_use)
        tables_text = self.get_table_list_for_prompt()
        focused_context = f"\nFOCUSED MODE: Prioritize tables: {', '.join(tables_to_use)}\n" if self.selected_tables and len(self.selected_tables) < len(self.tables) else ""
        error_context = f"Previous error: {error_message}. Corrected the query.\n" if error_message else ""
        keyword_context = f"Matched keywords: {', '.join(matched_keywords)}\nUse case-insensitive LIKE for text columns (e.g., skills, languages).\n" if matched_keywords else ""
        skills_context = ""
        if "unique skills" in user_prompt.lower():
            skills_context = "For unique skills queries, select all skills from the skills column. Skills may be comma-separated or JSON arrays; post-processing will split them into individual unique skills.\n"
        
        return f"""
You are an expert SQL assistant. Generate ONLY valid SQLite SELECT queries.

RULES:
- ONLY the SQL query, no explanations
- Use exact table/column names from schema
- Enclose column names with spaces in square brackets
- Reference only existing tables
- End with semicolon
- Use case-insensitive LIKE for text searches
- Use proper SQLite syntax
- If the generated query contains LIKE operator then check for all possible patterns considering all cases (lowercase, uppercase, mixed case)
- If user asks about top # records, do not order by any column, just return the first # records
- If user asks about a specific table, focus on that table and its columns
- If user asks about a specific column, focus on that column in the relevant table
- If user asks about a specific value, use that value in the query, but check for typos
- If a type of skill is mentioned, try all combinations (e.g., "intermediate grooming" as "intermediate grooming", "grooming intermediate", etc.)

{tables_text}
{focused_context}
{schema_text}
{keyword_context}
{skills_context}
{error_context}User request: {user_prompt}

SQL Query:"""

    def stream_sql_from_together(self, prompt):
        """Stream SQL query from Together AI."""
        if not TOGETHER_API_KEY:
            logger.error("TOGETHER_API_KEY is not set")
            return None
        headers = {
            "Authorization": f"Bearer {TOGETHER_API_KEY}",
            "Content-Type": "application/json"
        }
        payload = {
            "model": MODEL_NAME,
            "messages": [{"role": "user", "content": prompt}],
            "stream": True,
            "temperature": 0.1,
            "top_p": 0.9,
            "max_tokens": 1024
        }
        try:
            response = requests.post(TOGETHER_API_URL, headers=headers, json=payload, stream=True)
            response.raise_for_status()
            full_response = ""
            logger.info("Generating SQL query...")
            for line in response.iter_lines(decode_unicode=True):
                if line and line != "data: [DONE]":
                    with open(DEBUG_LOG_PATH, "a", encoding="utf-8") as f:
                        f.write(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] Raw line: {line}\n")
                    if line.startswith("data:"):
                        try:
                            content = json.loads(line[5:])
                            if "choices" in content:
                                delta = content["choices"][0]["delta"].get("content", "")
                                full_response += delta
                        except json.JSONDecodeError as e:
                            logger.error(f"JSON Parse Error: {e}")
                            continue
            with open(DEBUG_LOG_PATH, "a", encoding="utf-8") as f:
                f.write(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] Full AI Response: {full_response}\n")
            logger.info(f"Generated SQL response: {full_response}")
            return full_response.strip()
        except requests.exceptions.RequestException as e:
            logger.error(f"API Request failed: {e}")
            return None
        except Exception as e:
            logger.error(f"API Error: {e}")
            return None

    def execute_sql(self, query, user_prompt=""):
        """Execute SQL query with skill extraction for 'unique skills' queries."""
        try:
            if not query or not query.strip():
                return None, "Empty or null query received"
            tables_to_validate = self.selected_tables or self.tables
            cleaned_query, is_valid, validation_message = self.clean_and_validate_query(query)
            logger.info(f"Cleaned query: {cleaned_query}")
            logger.info(f"Validation result: {is_valid} - {validation_message}")
            if not is_valid:
                return None, f"Invalid query - {validation_message}"
            logger.info(f"Executing SQL: {cleaned_query}")
            cursor = self.conn.cursor()
            cursor.execute(cleaned_query)
            rows = cursor.fetchall()
            col_names = [desc[0] for desc in cursor.description]
            logger.info(f"Fetched {len(rows)} rows with columns: {col_names}")
            
            if "unique skills" in user_prompt.lower() and 'skills' in [col.lower() for col in col_names]:
                unique_skills = self.extract_unique_skills(rows, col_names, 'skills')
                corrected_skills = [self.clean_and_spellcheck(skill) for skill in unique_skills]
                return {'columns': ['skill'], 'rows': [(skill,) for skill in corrected_skills]}, None
            
            return {'columns': col_names, 'rows': rows}, None
        except sqlite3.Error as e:
            logger.error(f"SQLite Error: {e}, Query: {query}")
            return None, f"SQLite Error: {e}"
        except Exception as e:
            logger.error(f"General Error: {e}, Query: {query}")
            return None, f"General Error: {e}"

    def process_query(self, user_input):
        """Process user input (natural language or SQL) and return results."""
        if not self.conn or not self.schema_info or not self.tables:
            return None, "Database not initialized or no tables found"
        logger.info(f"Processing query: {user_input}")
        if user_input.lower().startswith("select"):
            sql_query = user_input
        else:
            keywords = self.clean_and_spellcheck(user_input).split()
            noise_words = {'candidate', 'who', 'knows', 'and', 'speaks', 'as', 'well', 'with', 'in', 'for', 'to', 'has', 'is'}
            skill_keywords = [kw for kw in keywords if kw not in noise_words]
            matched_keywords = self.fuzzy_match_keywords(skill_keywords, self.text_content_cache) if self.text_content_cache else []
            logger.info(f"Keywords: {skill_keywords}, Matched: {matched_keywords}")
            
            last_error = None
            max_retries = 3
            for attempt in range(max_retries):
                try:
                    prompt = self.build_prompt(user_input, matched_keywords, last_error)
                    sql_response = self.stream_sql_from_together(prompt)
                    if not sql_response:
                        return None, "Failed to get response from AI"
                    sql_query, is_valid, validation_message = self.clean_and_validate_query(sql_response)
                    if not is_valid:
                        return None, f"Generated query failed validation: {validation_message}"
                    results, error = self.execute_sql(sql_query, user_input)
                    if error:
                        return None, error
                    self.chat_history.append({
                        "user": user_input,
                        "sql": sql_query,
                        "timestamp": datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                    })
                    return results, None
                except Exception as e:
                    last_error = str(e)
                    logger.error(f"Attempt {attempt + 1} failed: {last_error}")
                    if attempt == max_retries - 1:
                        return None, f"Failed after {max_retries} attempts: {last_error}"
        results, error = self.execute_sql(sql_query, user_input)
        if error:
            return None, error
        self.chat_history.append({
            "user": user_input,
            "sql": sql_query,
            "timestamp": datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        })
        return results, None

    def get_schema(self):
        """Return current database schema."""
        return self.schema_info, None

    def get_tables(self):
        """Return list of available tables."""
        return self.tables, None

    def select_specific_tables(self, table_numbers):
        """Select specific tables based on provided indices."""
        selected = []
        parts = [part.strip() for part in table_numbers.split(',')]
        for part in parts:
            if '-' in part:
                try:
                    start, end = map(int, part.split('-'))
                    for i in range(start, end + 1):
                        if 1 <= i <= len(self.tables):
                            table_name = self.tables[i - 1]
                            if table_name not in selected:
                                selected.append(table_name)
                except ValueError:
                    logger.warning(f"Invalid range format: {part}")
            else:
                try:
                    table_num = int(part)
                    if 1 <= table_num <= len(self.tables):
                        table_name = self.tables[table_num - 1]
                        if table_name not in selected:
                            selected.append(table_name)
                except ValueError:
                    logger.warning(f"Invalid number: {part}")
        if selected:
            self.selected_tables = selected
            self.text_content_cache = self.extract_text_content()
            logger.info(f"Selected tables: {', '.join(self.selected_tables)}")
        return self.selected_tables, None

    def close(self):
        """Close database connection."""
        if self.conn:
            self.conn.close()
            logger.info("Database connection closed")
