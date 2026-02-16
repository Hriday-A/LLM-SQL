#!/usr/bin/env python3
"""
FastAPI application for Excel to SQL conversion and SQL chatbot
"""

from fastapi import FastAPI, File, UploadFile, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel
import os
import uuid
from excel_to_sql import convert_excel_to_sql
from chatbot import SQLChatbot
import logging

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('api.log'),
        logging.StreamHandler()
    ]
)

logger = logging.getLogger(__name__)

app = FastAPI(title="Excel to SQL Chatbot API")

class QueryRequest(BaseModel):
    query: str

class APIResponse(BaseModel):
    status: str
    message: str
    data: dict = None

# Global chatbot instance (will be initialized after first Excel upload)
chatbot = None
db_path = "excel_data.db"

@app.post("/upload-excel")
async def upload_excel(file: UploadFile = File(...)):
    """
    Upload an Excel file and convert it to SQLite
    """
    try:
        if not file.filename or not file.filename.endswith(('.xlsx', '.xls')):
            raise HTTPException(status_code=400, detail="Invalid file format. Only .xlsx or .xls allowed")
        
        # Save uploaded file
        upload_dir = "uploads"
        os.makedirs(upload_dir, exist_ok=True)
        file_path = os.path.join(upload_dir, f"{uuid.uuid4().hex}_{file.filename}")
        with open(file_path, "wb") as buffer:
            buffer.write(await file.read())
        
        # Convert Excel to SQL
        global chatbot
        success = convert_excel_to_sql(file_path, db_path)
        if not success:
            raise HTTPException(status_code=500, detail="Failed to convert Excel to SQL")
        
        # Initialize chatbot with the new database
        chatbot = SQLChatbot(db_path)
        if not chatbot.conn or not chatbot.tables:
            raise HTTPException(status_code=500, detail="Failed to initialize database")
        
        return JSONResponse(content=APIResponse(
            status="success",
            message="Excel file processed and database initialized",
            data={"db_path": db_path, "tables": chatbot.tables}
        ).dict())
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error processing Excel file: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Error processing Excel file: {str(e)}")

@app.post("/query")
async def query_database(request: QueryRequest):
    """
    Process a natural language or SQL query
    """
    try:
        global chatbot
        if chatbot is None:
            raise HTTPException(status_code=400, detail="Database not initialized. Please upload an Excel file first.")
        
        results, error = chatbot.process_query(request.query)
        if error:
            raise HTTPException(status_code=400, detail=error)
        
        return JSONResponse(content=APIResponse(
            status="success",
            message="Query executed successfully",
            data=results
        ).dict())
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error processing query: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Error processing query: {str(e)}")

@app.get("/schema")
async def get_schema():
    """
    Get current database schema
    """
    try:
        global chatbot
        if chatbot is None:
            raise HTTPException(status_code=400, detail="Database not initialized. Please upload an Excel file first.")
        
        schema, error = chatbot.get_schema()
        if error:
            raise HTTPException(status_code=400, detail=error)
        
        return JSONResponse(content=APIResponse(
            status="success",
            message="Schema retrieved successfully",
            data=schema
        ).dict())
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error retrieving schema: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Error retrieving schema: {str(e)}")

@app.get("/tables")
async def get_tables():
    """
    Get list of available tables
    """
    try:
        global chatbot
        if chatbot is None:
            raise HTTPException(status_code=400, detail="Database not initialized. Please upload an Excel file first.")
        
        tables, error = chatbot.get_tables()
        if error:
            raise HTTPException(status_code=400, detail=error)
        
        return JSONResponse(content=APIResponse(
            status="success",
            message="Tables retrieved successfully",
            data={"tables": tables}
        ).dict())
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error retrieving tables: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Error retrieving tables: {str(e)}")

@app.on_event("shutdown")
async def shutdown_event():
    """
    Cleanup on shutdown
    """
    global chatbot
    if chatbot:
        chatbot.close()
        logger.info("API shutdown: Database connection closed")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
