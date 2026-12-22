import sys

file_path = 'app/content_engine/writer/service.py'
old_line = '        if metadata["fresh"]:\n            readings = []'
new_line = '        readings = []\n        if metadata.get("fresh"):'

# Read file
with open(file_path, 'r', encoding='utf-8') as file:
    content = file.read()

# Replace line
new_content = content.replace(old_line, new_line)

# Write back
with open(file_path, 'w', encoding='utf-8') as file:
    file.write(new_content)

print("Dominance context calculation fixed successfully")