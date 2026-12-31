import csv, sqlite3

db = sqlite3.connect("hr_data.db")
cursor = db.execute("SELECT * FROM employees")
columns = [c[0] for c in cursor.description]
rows = cursor.fetchall()

with open("employees_view.csv", "w", newline="", encoding="utf-8") as f:
    writer = csv.writer(f)
    writer.writerow(columns)
    writer.writerows(rows)

print(f"Saved {len(rows)} employees to employees_view.csv")
db.close()