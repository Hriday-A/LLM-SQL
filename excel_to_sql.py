#!/usr/bin/env python3
"""
Excel to SQL conversion module
"""

import pandas as pd
import sqlite3
import pymysql
from sqlalchemy import create_engine, text, inspect
from sqlalchemy.exc import SQLAlchemyError
import os
import re
import logging
from pathlib import Path
from typing import Dict, Optional, Any, List
import sys

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('excel_to_sql.log'),
        logging.StreamHandler(sys.stdout)
    ]
)

logger = logging.getLogger(__name__)

class ExcelParser:
    """Class to handle Excel file parsing and data processing"""
    
    def __init__(self):
        # Configure your Excel file path here
        self.excel_file_path = self._get_default_excel_path()
        
    def _get_default_excel_path(self) -> str:
        """
        Set your Excel file path here
        You can use relative or absolute paths
        """
        return "Excel/Employer_Jobseekers_Data.xlsx"
    
    def set_excel_path(self, file_path: str) -> None:
        """Set custom Excel file path"""
        self.excel_file_path = file_path
        logger.info(f"Excel file path set to: {file_path}")
    
    def get_excel_path(self) -> str:
        """Get current Excel file path"""
        return self.excel_file_path
    
    def parse_excel(self, file_path: Optional[str] = None) -> Dict[str, pd.DataFrame]:
        """
        Parse Excel file and return dictionary of DataFrames
        """
        if file_path is None:
            file_path = self.excel_file_path
            
        try:
            logger.info(f"Reading Excel file: {file_path}")
            excel_data = pd.read_excel(
                file_path, 
                sheet_name=None,
                header=0,
                na_values=['', ' ', 'N/A', 'NA', 'null', 'NULL']
            )
            logger.info(f"Successfully read {len(excel_data)} sheets from Excel file")
            for sheet_name, df in excel_data.items():
                logger.info(f"Sheet '{sheet_name}': {df.shape[0]} rows, {df.shape[1]} columns")
            return excel_data
        except FileNotFoundError:
            logger.error(f"Excel file not found: {file_path}")
            return {}
        except Exception as e:
            logger.error(f"Error reading Excel file: {str(e)}")
            return {}
    
    def clean_dataframe(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        Clean and prepare DataFrame for SQL insertion
        """
        try:
            cleaned_df = df.copy()
            cleaned_df = cleaned_df.dropna(how='all')
            cleaned_df = cleaned_df.dropna(axis=1, how='all')
            cleaned_df.columns = [self.sanitize_column_name(col) for col in cleaned_df.columns]
            cleaned_df = self._handle_duplicate_columns(cleaned_df)
            cleaned_df = self._optimize_datatypes(cleaned_df)
            string_columns = cleaned_df.select_dtypes(include=['object']).columns
            for col in string_columns:
                cleaned_df[col] = cleaned_df[col].astype(str).str.strip()
                cleaned_df[col] = cleaned_df[col].replace('nan', pd.NA)
            logger.info(f"DataFrame cleaned: {cleaned_df.shape[0]} rows, {cleaned_df.shape[1]} columns")
            return cleaned_df
        except Exception as e:
            logger.error(f"Error cleaning DataFrame: {str(e)}")
            return df
    
    def sanitize_column_name(self, column_name: str) -> str:
        """
        Sanitize column names for SQL compatibility
        """
        col_name = str(column_name) if pd.notna(column_name) else "unnamed_column"
        col_name = re.sub(r'[^\w]', '_', col_name)
        col_name = re.sub(r'_+', '_', col_name)
        col_name = col_name.strip('_')
        if col_name and col_name[0].isdigit():
            col_name = f"col_{col_name}"
        if not col_name:
            col_name = "unnamed_column"
        return col_name.lower()
    
    def sanitize_table_name(self, table_name: str) -> str:
        """
        Sanitize table names for SQL compatibility
        """
        table_name = str(table_name) if pd.notna(table_name) else "data_table"
        table_name = re.sub(r'[^\w]', '_', table_name)
        table_name = re.sub(r'_+', '_', table_name)
        table_name = table_name.strip('_')
        if table_name and table_name[0].isdigit():
            table_name = f"table_{table_name}"
        if not table_name:
            table_name = "data_table"
        return table_name.lower()
    
    def _handle_duplicate_columns(self, df: pd.DataFrame) -> pd.DataFrame:
        """Handle duplicate column names by adding suffixes"""
        columns = df.columns.tolist()
        seen = {}
        new_columns = []
        for col in columns:
            if col in seen:
                seen[col] += 1
                new_columns.append(f"{col}_{seen[col]}")
            else:
                seen[col] = 0
                new_columns.append(col)
        df.columns = new_columns
        return df
    
    def _optimize_datatypes(self, df: pd.DataFrame) -> pd.DataFrame:
        """Optimize DataFrame data types for better SQL compatibility"""
        try:
            for col in df.columns:
                if df[col].dtype == 'object':
                    numeric_series = pd.to_numeric(df[col], errors='coerce')
                    if not numeric_series.isna().all():
                        non_na_count = numeric_series.notna().sum()
                        total_count = len(df[col])
                        if non_na_count / total_count > 0.5:
                            df[col] = numeric_series
            for col in df.columns:
                if df[col].dtype == 'object':
                    try:
                        datetime_series = pd.to_datetime(df[col], errors='coerce', infer_datetime_format=True)
                        if not datetime_series.isna().all():
                            non_na_count = datetime_series.notna().sum()
                            total_count = len(df[col])
                            if non_na_count / total_count > 0.3:
                                df[col] = datetime_series
                    except:
                        pass
            return df
        except Exception as e:
            logger.warning(f"Error optimizing data types: {str(e)}")
            return df
    
    def get_excel_info(self, file_path: Optional[str] = None) -> Dict[str, Any]:
        """
        Get information about the Excel file without loading all data
        """
        if file_path is None:
            file_path = self.excel_file_path
        try:
            excel_file = pd.ExcelFile(file_path)
            sheet_names = excel_file.sheet_names
            info = {
                'file_path': file_path,
                'file_size': os.path.getsize(file_path),
                'sheet_count': len(sheet_names),
                'sheet_names': sheet_names
            }
            sheet_info = {}
            for sheet in sheet_names:
                try:
                    df = pd.read_excel(file_path, sheet_name=sheet, nrows=0)
                    sheet_info[sheet] = {
                        'column_count': len(df.columns),
                        'columns': df.columns.tolist()
                    }
                except Exception as e:
                    sheet_info[sheet] = {'error': str(e)}
            info['sheets'] = sheet_info
            return info
        except Exception as e:
            logger.error(f"Error getting Excel file info: {str(e)}")
            return {'error': str(e)}

class SQLHandler:
    """Class to handle SQL database operations"""
    
    def __init__(self, db_type: str = "sqlite", **kwargs):
        self.db_type = db_type.lower()
        self.engine = None
        self.connection = None
        if self.db_type == "sqlite":
            self.db_path = kwargs.get('db_path', 'excel_data.db')
        else:
            self.host = kwargs.get('host', 'localhost')
            self.port = kwargs.get('port', 3306 if db_type == 'mysql' else 5432)
            self.database = kwargs.get('database', 'excel_data')
            self.username = kwargs.get('username', 'root')
            self.password = kwargs.get('password', '')
    
    def connect(self) -> bool:
        """
        Establish database connection
        """
        try:
            if self.db_type == "sqlite":
                connection_string = f"sqlite:///{self.db_path}"
                self.engine = create_engine(connection_string, echo=False)
                logger.info(f"Connected to SQLite database: {self.db_path}")
            elif self.db_type == "mysql":
                connection_string = f"mysql+pymysql://{self.username}:{self.password}@{self.host}:{self.port}/{self.database}"
                self.engine = create_engine(connection_string, echo=False)
                logger.info(f"Connected to MySQL database: {self.host}:{self.port}/{self.database}")
            elif self.db_type == "postgresql":
                connection_string = f"postgresql://{self.username}:{self.password}@{self.host}:{self.port}/{self.database}"
                self.engine = create_engine(connection_string, echo=False)
                logger.info(f"Connected to PostgreSQL database: {self.host}:{self.port}/{self.database}")
            else:
                logger.error(f"Unsupported database type: {self.db_type}")
                return False
            with self.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return True
        except Exception as e:
            logger.error(f"Failed to connect to database: {str(e)}")
            return False
    
    def create_and_insert_table(self, table_name: str, df: pd.DataFrame, 
                               if_exists: str = 'replace') -> bool:
        """
        Create table and insert DataFrame data
        """
        try:
            if self.engine is None:
                logger.error("No database connection established")
                return False
            df.to_sql(
                name=table_name,
                con=self.engine,
                if_exists=if_exists,
                index=False,
                method='multi',
                chunksize=1000
            )
            logger.info(f"Successfully created table '{table_name}' with {len(df)} rows")
            self._log_table_schema(table_name)
            return True
        except Exception as e:
            logger.error(f"Failed to create/insert table '{table_name}': {str(e)}")
            return False
    
    def execute_query(self, query: str) -> Optional[pd.DataFrame]:
        """
        Execute SQL query and return results as DataFrame
        """
        try:
            if self.engine is None:
                logger.error("No database connection established")
                return None
            result_df = pd.read_sql_query(query, self.engine)
            logger.info(f"Query executed successfully, returned {len(result_df)} rows")
            return result_df
        except Exception as e:
            logger.error(f"Failed to execute query: {str(e)}")
            return None
    
    def get_table_list(self) -> List[str]:
        """
        Get list of all tables in the database
        """
        try:
            if self.engine is None:
                logger.error("No database connection established")
                return []
            inspector = inspect(self.engine)
            tables = inspector.get_table_names()
            logger.info(f"Found {len(tables)} tables in database")
            return tables
        except Exception as e:
            logger.error(f"Failed to get table list: {str(e)}")
            return []
    
    def get_table_info(self, table_name: str) -> Dict[str, Any]:
        """
        Get information about a specific table
        """
        try:
            if self.engine is None:
                logger.error("No database connection established")
                return {}
            inspector = inspect(self.engine)
            columns = inspector.get_columns(table_name)
            with self.engine.connect() as conn:
                result = conn.execute(text(f"SELECT COUNT(*) FROM {table_name}"))
                row_count = result.scalar()
            table_info = {
                'table_name': table_name,
                'row_count': row_count,
                'column_count': len(columns),
                'columns': [
                    {
                        'name': col['name'],
                        'type': str(col['type']),
                        'nullable': col.get('nullable', True),
                        'default': col.get('default')
                    }
                    for col in columns
                ]
            }
            return table_info
        except Exception as e:
            logger.error(f"Failed to get table info for '{table_name}': {str(e)}")
            return {}
    
    def _log_table_schema(self, table_name: str) -> None:
        """Log table schema information"""
        try:
            table_info = self.get_table_info(table_name)
            if table_info:
                logger.info(f"Table '{table_name}' schema:")
                for col in table_info['columns']:
                    logger.info(f"  - {col['name']}: {col['type']}")
        except Exception as e:
            logger.warning(f"Could not log schema for table '{table_name}': {str(e)}")
    
    def close(self) -> None:
        """Close database connection"""
        try:
            if self.engine:
                self.engine.dispose()
                logger.info("Database connection closed")
        except Exception as e:
            logger.error(f"Error closing database connection: {str(e)}")

def convert_excel_to_sql(excel_path: str, db_path: str = "excel_data.db") -> bool:
    """Main function to orchestrate Excel to SQL conversion"""
    try:
        logger.info("Starting Excel to SQL conversion process...")
        parser = ExcelParser()
        sql_handler = SQLHandler(db_type="sqlite", db_path=db_path)
        parser.set_excel_path(excel_path)
        excel_file = parser.get_excel_path()
        
        if not excel_file or not os.path.exists(excel_file):
            logger.error(f"Excel file not found: {excel_file}")
            return False
        
        logger.info(f"Processing Excel file: {excel_file}")
        dataframes = parser.parse_excel(excel_file)
        
        if not dataframes:
            logger.error("No data found in Excel file")
            return False
        
        if not sql_handler.connect():
            logger.error("Failed to connect to database")
            return False
        
        success_count = 0
        for sheet_name, df in dataframes.items():
            logger.info(f"Processing sheet: {sheet_name}")
            cleaned_df = parser.clean_dataframe(df)
            table_name = parser.sanitize_table_name(sheet_name)
            if sql_handler.create_and_insert_table(table_name, cleaned_df):
                logger.info(f"Successfully inserted data from sheet '{sheet_name}' into table '{table_name}'")
                success_count += 1
            else:
                logger.error(f"Failed to insert data from sheet '{sheet_name}'")
        
        sql_handler.close()
        logger.info(f"Conversion completed. Successfully processed {success_count}/{len(dataframes)} sheets")
        return success_count > 0
    except Exception as e:
        logger.error(f"An error occurred during conversion: {str(e)}")
        return False

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description='Excel to SQL Converter')
    parser.add_argument('--excel', '-e', type=str, required=True, help='Path to Excel file')
    parser.add_argument('--db', '-d', type=str, default='excel_data.db', help='Path to SQLite database file')
    args = parser.parse_args()
    success = convert_excel_to_sql(args.excel, args.db)
    if success:
        print("\n✅ Excel to SQL conversion completed successfully!")
        sys.exit(0)
    else:
        print("\n❌ Excel to SQL conversion failed!")
        sys.exit(1)