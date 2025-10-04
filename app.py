from flask import Flask, render_template, request, redirect, url_for, flash, send_from_directory, send_file, abort, session
from io import BytesIO
import mimetypes
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, login_required, logout_user, current_user
from werkzeug.security import generate_password_hash, check_password_hash
import os
import hashlib
import pytesseract
from PIL import Image
import cv2
import numpy as np
import pandas as pd
import re
from datetime import datetime
from blockchain import get_blockchain_manager

app = Flask(__name__)
app.config['SECRET_KEY'] = 'your_super_secret_key'
app.config['UPLOAD_FOLDER'] = 'invoices'
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///employees.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db = SQLAlchemy(app)

login_manager = LoginManager()
login_manager.init_app(app)
login_manager.login_view = 'login'

# Create the uploads directory if it doesn't exist
if not os.path.exists(app.config['UPLOAD_FOLDER']):
    os.makedirs(app.config['UPLOAD_FOLDER'])

# Database Models
class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(120), nullable=False)

class Employee(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.String(20), unique=True, nullable=False)
    name = db.Column(db.String(100), nullable=False)
    department = db.Column(db.String(100), nullable=False)
    allowance = db.Column(db.Float, nullable=False, default=0.0)
    blockchain_tx = db.Column(db.String(66), nullable=True)

class Invoice(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    filename = db.Column(db.String(200), nullable=False)
    hash = db.Column(db.String(64), unique=True, nullable=False)
    employee_id = db.Column(db.Integer, db.ForeignKey('employee.id'), nullable=False)
    employee = db.relationship('Employee', backref=db.backref('invoices', lazy=True))
    upload_date = db.Column(db.DateTime, default=datetime.utcnow)
    image_data = db.Column(db.LargeBinary, nullable=False)
    gross_total = db.Column(db.Float, nullable=True)
    blockchain_tx = db.Column(db.String(66), nullable=True)
    verification_tx = db.Column(db.String(66), nullable=True)

@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

# Create tables
@app.before_request
def create_tables():
    db.create_all()

# Utility function to check for duplicate invoices
def calculate_file_hash(filepath):
    """Calculates the SHA256 hash of a file."""
    hasher = hashlib.sha256()
    with open(filepath, 'rb') as f:
        buf = f.read()
        hasher.update(buf)
    return hasher.hexdigest()

# Normalize date format
def normalize_date(date_str):
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(date_str, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return date_str.strip()

# Clean text for comparison
def clean_text(val):
    return re.sub(r"\s+", "", str(val)).lower()

# Extract fields from OCR text
def extract_fields(text):
    fields = {}

    fields["Invoice No"] = re.search(r"Invoice no[:\s]*([0-9]+)", text, re.IGNORECASE)
    date_match = re.search(r"Date[:\s]*([0-9]{2}[-/\.][0-9]{2}[-/\.][0-9]{4})", text, re.IGNORECASE)
    if not date_match:
        date_match = re.search(r"\b([0-9]{2}[-/\.][0-9]{2}[-/\.][0-9]{4})\b", text)
    fields["Date"] = date_match

    fields["Seller Tax ID"] = re.search(r"Tax Id[:\s]*([0-9\-]+)", text)
    buyer_tax_ids = re.findall(r"Tax Id[:\s]*([0-9\-]+)", text)
    fields["Buyer Tax ID"] = buyer_tax_ids[1] if len(buyer_tax_ids) > 1 else "Not found"

    fields["IBAN"] = re.search(r"IBAN[:\s]*([A-Z0-9]+)", text)

    vat_match = re.findall(r"(\$[ \t]*[0-9\s.,]+)", text)
    fields["VAT"] = vat_match[-2].strip().replace(" ", "") if len(vat_match) >= 2 else "Not found"

    lines = text.splitlines()
    gross_worth = "Not found"
    for i, line in enumerate(lines):
        if "Gross worth" in line or "Gross Total" in line:
            for j in range(i + 1, len(lines)):
                next_line = lines[j].strip()
                if next_line.startswith("$"):
                    gross_worth = next_line.replace(" ", "")
                    break
            break
    if gross_worth == "Not found":
        for line in lines:
            if re.search(r"\$[0-9,.]+", line):
                gross_worth = re.search(r"\$[0-9,.]+", line).group(0).replace(" ", "")
                break
    fields["Gross Worth"] = gross_worth

    result = {}
    for key, match in fields.items():
        if isinstance(match, str):
            result[key] = match.strip()
        elif match:
            result[key] = match.group(1).strip()
        else:
            result[key] = "Not found"

    if result.get("Date") != "Not found":
        result["Date"] = normalize_date(result["Date"])

    return result

# Main Routes
@app.route('/')
def index():
    return render_template('index.html')

# Remove duplicate register_employee function to avoid endpoint overwrite error
# The register_employee function is already defined with blockchain saving logic
# So no need to redefine it here

# If you want to rename or refactor, do it here, but currently skipping duplicate definition

@app.route('/upload', methods=['GET', 'POST'])
def upload_invoice():
    employees = Employee.query.all()
    if not employees:
        flash('No employees registered. Please register an employee first.')
        return redirect(url_for('register_employee'))

    if request.method == 'POST':
        employee_id = int(request.form['employee'])
        file = request.files['invoice']

        if file.filename == '':
            flash('No file selected.', 'danger')
            return redirect(url_for('upload_invoice'))

        # Get the employee object first
        employee = Employee.query.get(employee_id)

        # Read file data
        file.stream.seek(0)
        buf = file.stream.read()

        # Save the invoice details to the database with relative path
        relative_path = f"{employee.employee_id}/{file.filename}"
        file_path = os.path.join(app.config['UPLOAD_FOLDER'], relative_path)
        os.makedirs(os.path.dirname(file_path), exist_ok=True)
        with open(file_path, 'wb') as f:
            f.write(buf)

        # Calculate hash
        hasher = hashlib.sha256()
        hasher.update(buf)
        file_hash = hasher.hexdigest()

        # Check for duplicate hash in the database
        existing_invoice = Invoice.query.filter_by(hash=file_hash).first()
        if existing_invoice:
            flash(f'DUPLICATE INVOICE! This invoice was already uploaded by {existing_invoice.employee.name}.', 'danger')
            return render_template('upload.html', employees=employees)

        # Perform OCR to extract gross total
        try:
            image = Image.open(BytesIO(buf))
            text = pytesseract.image_to_string(image)
            extracted_fields = extract_fields(text)
            gross_total_str = extracted_fields.get("Gross Worth", "Not found")
            if gross_total_str != "Not found":
                # Remove $ and commas, convert to float
                gross_total_value = float(re.sub(r'[^\d.]', '', gross_total_str))
            else:
                gross_total_value = None
        except Exception as e:
            gross_total_value = None
            flash(f'OCR extraction failed: {str(e)}', 'warning')

        # Check if gross total is within allowance
        if gross_total_value is not None and gross_total_value > employee.allowance:
            flash(f'Invoice gross total ${gross_total_value:.2f} exceeds employee allowance of ${employee.allowance:.2f}. Upload rejected.', 'danger')
            return render_template('upload.html', employees=employees)

        new_invoice = Invoice(filename=relative_path, hash=file_hash, employee=employee, image_data=buf, gross_total=gross_total_value)
        db.session.add(new_invoice)
        db.session.commit()

        # Store invoice hash on blockchain
        try:
            blockchain_manager = get_blockchain_manager()
            tx_hash = blockchain_manager.store_invoice_hash(bytes.fromhex(file_hash), int(employee.employee_id))
            new_invoice.blockchain_tx = tx_hash
            db.session.commit()
            flash(f'Invoice hash stored on blockchain. Transaction: {tx_hash}', 'info')
        except Exception as e:
            flash(f'Blockchain storage failed: {str(e)}', 'warning')

        flash('Invoice uploaded and saved successfully!', 'success')
        return render_template('upload.html', employees=employees)

    return render_template('upload.html', employees=employees)

@app.route('/verify', methods=['GET', 'POST'])
def verify():
    extracted_data = None
    comparison = None
    result = None
    mismatches = []

    if request.method == 'POST':
        image_file = request.files.get('image')
        excel_file = request.files.get('excel')

        if not image_file or image_file.filename == '':
            flash('Please upload an invoice image.', 'danger')
            return redirect(url_for('verify'))

        if not excel_file or excel_file.filename == '':
            flash('Please upload an Excel file.', 'danger')
            return redirect(url_for('verify'))

        # Process image with OCR
        image = Image.open(image_file)
        text = pytesseract.image_to_string(image)
        extracted_data = extract_fields(text)

        # Read Excel
        df = pd.read_excel(excel_file)
        df.columns = [col.strip().lower() for col in df.columns]

        invoice_no = str(extracted_data["Invoice No"]).strip()
        match_row = df[df[df.columns[0]].astype(str).str.strip() == invoice_no]

        if match_row.empty:
            result = 'not_found'
        else:
            row = match_row.iloc[0]
            comparison = []
            for key in extracted_data:
                field_val = extracted_data[key]
                excel_raw = row.get(key.lower(), "")

                # Date comparison
                if key == "Date":
                    try:
                        field_val_date = datetime.strptime(field_val, "%Y-%m-%d").date()
                        if isinstance(excel_raw, (pd.Timestamp, datetime)):
                            excel_val_date = excel_raw.date()
                        elif isinstance(excel_raw, (int, float)):
                            excel_val_date = (datetime(1899, 12, 30) + pd.to_timedelta(excel_raw, unit='D')).date()
                        else:
                            excel_val_date = datetime.strptime(str(excel_raw).strip(), "%Y-%m-%d").date()

                        comparison.append({'key': key, 'extracted': str(field_val_date), 'excel': str(excel_val_date)})

                        if field_val_date != excel_val_date:
                            mismatches.append(key)
                        continue
                    except Exception:
                        mismatches.append(key)
                        comparison.append({'key': key, 'extracted': field_val, 'excel': str(excel_raw)})
                        continue

                # Currency cleanup
                if key in ["VAT", "Gross Worth"]:
                    field_val_numeric = re.sub(r'[^\d]', '', field_val.replace("$", "").replace("$ ", ""))
                    excel_numeric = re.sub(r'[^\d]', '', str(excel_raw).replace("$", "").replace(" ", ""))
                    comparison.append({'key': key, 'extracted': field_val, 'excel': str(excel_raw).strip()})
                    if field_val_numeric != excel_numeric:
                        mismatches.append(key)
                else:
                    excel_val = str(excel_raw).strip()
                    comparison.append({'key': key, 'extracted': field_val, 'excel': excel_val})
                    if clean_text(field_val) != clean_text(excel_val):
                        mismatches.append(key)

            if mismatches:
                result = 'fraud'
            else:
                result = 'correct'

        if result in ['correct', 'fraud']:
            image_file.stream.seek(0)
            img_buf = image_file.stream.read()
            img_hash = hashlib.sha256(img_buf).hexdigest()
            is_fraud = result == 'fraud'
            details = ', '.join(mismatches) if mismatches else 'No mismatches'
            try:
                bc = get_blockchain_manager()
                tx_hash = bc.store_verification_result(bytes.fromhex(img_hash), is_fraud, details)
                invoice = Invoice.query.filter_by(hash=img_hash).first()
                if invoice:
                    invoice.verification_tx = tx_hash
                    db.session.commit()
            except Exception as e:
                flash(f'Verification completed but blockchain storage failed: {str(e)}', 'warning')

    return render_template('verify.html', extracted_data=extracted_data, comparison=comparison, result=result, mismatches=mismatches)

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        remember = 'remember' in request.form
        user = User.query.filter_by(username=username).first()
        if not user:
            flash('Account not found. Please sign up first.', 'danger')
            return render_template('login.html')
        if not check_password_hash(user.password_hash, password):
            flash('Invalid password.', 'danger')
            return render_template('login.html')
        login_user(user, remember=remember)
        return redirect(url_for('index'))
    return render_template('login.html')

@app.route('/signup', methods=['GET', 'POST'])
def signup():
    if request.method == 'POST':
        username = request.form['username']
        email = request.form['email']
        password = request.form['password']
        confirm_password = request.form['confirm_password']

        if password != confirm_password:
            flash('Passwords do not match', 'danger')
            return render_template('signup.html')

        if User.query.filter_by(username=username).first():
            flash('Username already exists', 'danger')
            return render_template('signup.html')

        if User.query.filter_by(email=email).first():
            flash('Email already exists', 'danger')
            return render_template('signup.html')

        hashed_password = generate_password_hash(password, method='pbkdf2:sha256')
        new_user = User(username=username, email=email, password_hash=hashed_password)
        db.session.add(new_user)
        db.session.commit()
        flash('Account created successfully! Please log in.', 'success')
        return redirect(url_for('login'))
    return render_template('signup.html')

@app.route('/logout')
def logout():
    logout_user()
    return redirect(url_for('index'))

@app.route('/employee_management')
def employee_management():
    employees = Employee.query.all()
    # Calculate total gross total claimed per employee
    employee_gross_totals = {}
    for employee in employees:
        total_gross = sum(invoice.gross_total or 0 for invoice in employee.invoices)
        employee_gross_totals[employee.id] = total_gross
    return render_template('employee_management.html', employees=employees, employee_gross_totals=employee_gross_totals)

# Save employee management data to blockchain
def save_employee_to_blockchain(employee):
    try:
        bc = get_blockchain_manager()
        employee_data = f"{employee.employee_id}{employee.name}{employee.department}"
        data_hash = hashlib.sha256(employee_data.encode()).hexdigest()
        tx_hash = bc.store_employee_hash(int(employee.employee_id), bytes.fromhex(data_hash))
        employee.blockchain_tx = tx_hash
        db.session.commit()
    except Exception as e:
        print(f"Failed to save employee {employee.employee_id} to blockchain: {e}")

# Update employee registration to save to blockchain
@app.route('/register', methods=['GET', 'POST'])
def register_employee():
    if request.method == 'POST':
        employee_id = request.form['employee_id']
        name = request.form['name']
        department = request.form['department']
        allowance = float(request.form['allowance'])

        existing_employee = Employee.query.filter_by(employee_id=employee_id).first()
        if existing_employee:
            flash('Employee ID already exists. Please use a different one.')
            return redirect(url_for('register_employee'))

        new_employee = Employee(employee_id=employee_id, name=name, department=department, allowance=allowance)
        db.session.add(new_employee)
        db.session.commit()

        # Save employee to blockchain
        save_employee_to_blockchain(new_employee)

        flash('Employee registered successfully!', 'success')
        return render_template('register.html')

    return render_template('register.html')

@app.route('/serve_invoice/<path:filename>')
def serve_invoice(filename):
    try:
        # Securely serve invoice files from the invoices directory
        return send_from_directory(app.config['UPLOAD_FOLDER'], filename)
    except Exception:
        abort(404)

@app.route('/employee_id_check', methods=['GET', 'POST'])
def employee_id_check():
    result = None
    if request.method == 'POST':
        image_file = request.files.get('image')
        if not image_file or image_file.filename == '':
            flash('Please upload an invoice image.', 'danger')
            return redirect(url_for('employee_id_check'))

        # Process image with OCR using cv2
        pil_img = Image.open(image_file)
        cv2_img = cv2.cvtColor(np.array(pil_img), cv2.COLOR_RGB2BGR)
        gray = cv2.cvtColor(cv2_img, cv2.COLOR_BGR2GRAY)
        text = pytesseract.image_to_string(gray)
        match = re.search(r'Employee[_\s]?ID[:\s]*([0-9]+)', text, re.IGNORECASE)
        if match:
            result = match.group(1)
        else:
            result = 'Not found'

    return render_template('employee_id_check.html', result=result)

@app.route('/blockchain_verify', methods=['GET', 'POST'])
def blockchain_verify():
    result = None
    if request.method == 'POST':
        hash_input = request.form.get('hash')
        if not hash_input:
            flash('Please provide a hash to verify.', 'danger')
            return redirect(url_for('blockchain_verify'))

        try:
            bc = get_blockchain_manager()
            exists = bc.verify_invoice_integrity(bytes.fromhex(hash_input))
            if exists:
                result = 'Hash exists on blockchain'
            else:
                result = 'Hash not found on blockchain'
        except Exception as e:
            flash(f'Blockchain verification failed: {str(e)}', 'danger')
            return redirect(url_for('blockchain_verify'))

    return render_template('blockchain_verify.html', result=result)

if __name__ == '__main__':
    with app.app_context():
        db.drop_all()
        db.create_all()
    try:
        bc = get_blockchain_manager()
        bc.deploy_contract()
        print("Blockchain contract deployed successfully")
    except Exception as e:
        print(f"Blockchain deployment failed: {e}")
    app.run(debug=True)
