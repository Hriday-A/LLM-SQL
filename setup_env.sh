#!/bin/bash

# Define virtual environment name and directory
VENV_NAME="chatbot_env"
PROJECT_DIR="$(pwd)"

# Create virtual environment
echo "Creating virtual environment: $VENV_NAME"
python3 -m venv "$PROJECT_DIR/$VENV_NAME"

# Activate virtual environment
echo "Activating virtual environment..."
source "$PROJECT_DIR/$VENV_NAME/bin/activate"

# Upgrade pip
echo "Upgrading pip..."
pip install --upgrade pip

# Install dependencies
echo "Installing dependencies..."
pip install fastapi uvicorn pydantic pandas sqlalchemy pymysql openpyxl requests fuzzywuzzy python-Levenshtein symspellpy sqlparse

# Download SymSpell dictionary
echo "Downloading SymSpell dictionary..."
DICT_URL="https://raw.githubusercontent.com/wolfgarbe/SymSpell/master/SymSpell/frequency_dictionary_en_82_765.txt"
DICT_PATH="$PROJECT_DIR/frequency_dictionary_en_82_765.txt"
curl -o "$DICT_PATH" "$DICT_URL" || {
    echo "Failed to download SymSpell dictionary. Spell-checking will be skipped."
}

# Create empty equine_dict.txt (custom dictionary)
echo "Creating empty equine_dict.txt..."
touch "$PROJECT_DIR/equine_dict.txt"

# Verify installation
echo "Verifying installed packages..."
pip list

# Instructions to activate the virtual environment
echo ""
echo "Setup complete! To activate the virtual environment, run:"
echo "  source $PROJECT_DIR/$VENV_NAME/bin/activate"
echo "To deactivate, run:"
echo "  deactivate"
echo "To start the FastAPI server, run:"
echo "  uvicorn api:app --host 0.0.0.0 --port 8000"