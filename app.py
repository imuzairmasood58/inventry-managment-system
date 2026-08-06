from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify
import pyodbc 
from functools import wraps
import hashlib
from datetime import datetime, timedelta
import time

app = Flask(__name__)
app.secret_key = 'your-super-secret-key-change-in-production'

# Database Configuration
SERVER = 'DESKTOP-V0OVRN2'
DATABASE = 'billingnew'

def get_connection(db_name=DATABASE):
    try:
        connection_string = f"DRIVER={{ODBC Driver 17 for SQL Server}};SERVER={SERVER};DATABASE={db_name};Trusted_Connection=yes;"
        return pyodbc.connect(connection_string, autocommit=True)
    except Exception as e:
        print(f"Database connection error: {e}")
        return None

def row_to_dict(cursor, row):
    """Convert a pyodbc row to a dictionary."""
    return {column[0]: value for column, value in zip(cursor.description, row)}

def setup_database():
    """Check and setup database and tables on startup."""
    print("Checking database setup...")
    
    # 1. Create Database if it doesn't exist
    conn = get_connection('master')
    if conn:
        cursor = conn.cursor()
        cursor.execute(f"SELECT name FROM sys.databases WHERE name = '{DATABASE}'")
        if not cursor.fetchone():
            print(f"Creating database '{DATABASE}'...")
            cursor.execute(f"CREATE DATABASE {DATABASE}")
        conn.close()
    
    # 2. Setup Tables
    conn = get_connection()
    if conn:
        cursor = conn.cursor()
        
        # Define tables
        tables = [
            """
            IF NOT EXISTS (SELECT * FROM sysobjects WHERE name='Users' AND xtype='U')
            CREATE TABLE Users (
                user_id INT PRIMARY KEY IDENTITY(1,1),
                username VARCHAR(50) UNIQUE NOT NULL,
                user_password VARCHAR(255) NOT NULL,
                role VARCHAR(20) NOT NULL CHECK (role IN ('admin', 'cashier'))
            )
            """,
            """
            IF NOT EXISTS (SELECT * FROM sysobjects WHERE name='Category' AND xtype='U')
            CREATE TABLE Category (
                Category_id INT PRIMARY KEY IDENTITY(1,1),
                Category_name VARCHAR(100) NOT NULL,
                Description VARCHAR(MAX)
            )
            """,
            """
            IF NOT EXISTS (SELECT * FROM sysobjects WHERE name='Supplier' AND xtype='U')
            CREATE TABLE Supplier (
                Supplier_id INT PRIMARY KEY IDENTITY(1,1),
                Supplier_name VARCHAR(100) NOT NULL,
                Contact_number VARCHAR(20),
                Email VARCHAR(100),
                Address VARCHAR(MAX)
            )
            """,
            """
            IF NOT EXISTS (SELECT * FROM sysobjects WHERE name='Product' AND xtype='U')
            CREATE TABLE Product (
                Product_id INT PRIMARY KEY IDENTITY(1,1),
                Name VARCHAR(100) NOT NULL,
                Description VARCHAR(MAX),
                Category_id INT,
                Supplier_id INT,
                Unit_price DECIMAL(10, 2) NOT NULL,
                Quantity_In_Stock INT NOT NULL DEFAULT 0,
                Reorder_Level INT DEFAULT 10,
                Discount DECIMAL(5, 2) DEFAULT 0,
                FOREIGN KEY (Category_id) REFERENCES Category(Category_id) ON DELETE SET NULL,
                FOREIGN KEY (Supplier_id) REFERENCES Supplier(Supplier_id) ON DELETE SET NULL
            )
            """,
            """
            IF NOT EXISTS (SELECT * FROM sysobjects WHERE name='Invoice' AND xtype='U')
            CREATE TABLE Invoice (
                Invoice_id INT PRIMARY KEY IDENTITY(1,1),
                Customer_name VARCHAR(100),
                User_id INT,
                Invoice_date DATETIME NOT NULL DEFAULT GETDATE(),
                Total_Amount DECIMAL(10, 2) NOT NULL,
                Discount DECIMAL(10, 2) DEFAULT 0,
                Tax DECIMAL(10, 2) DEFAULT 0,
                Net_Amount DECIMAL(10, 2) NOT NULL,
                Payment_Method VARCHAR(50) DEFAULT 'Cash',
                FOREIGN KEY (User_id) REFERENCES Users(user_id) ON DELETE SET NULL
            )
            """,
            """
            IF NOT EXISTS (SELECT * FROM sysobjects WHERE name='Invoice_Items' AND xtype='U')
            CREATE TABLE Invoice_Items (
                Item_id INT PRIMARY KEY IDENTITY(1,1),
                Invoice_id INT NOT NULL,
                Product_id INT NOT NULL,
                Quantity INT NOT NULL,
                Unit_price DECIMAL(10, 2) NOT NULL,
                Subtotal DECIMAL(10, 2) NOT NULL,
                FOREIGN KEY (Invoice_id) REFERENCES Invoice(Invoice_id) ON DELETE CASCADE,
                FOREIGN KEY (Product_id) REFERENCES Product(Product_id) ON DELETE NO ACTION
            )
            """,
            """
            IF NOT EXISTS (SELECT * FROM sysobjects WHERE name='Inventory_Stock_Log' AND xtype='U')
            CREATE TABLE Inventory_Stock_Log (
                Log_id INT PRIMARY KEY IDENTITY(1,1),
                Product_id INT NOT NULL,
                Quantity_Changed INT NOT NULL,
                Change_Date DATETIME NOT NULL DEFAULT GETDATE(),
                Updated_By INT,
                FOREIGN KEY (Product_id) REFERENCES Product(Product_id) ON DELETE CASCADE,
                FOREIGN KEY (Updated_By) REFERENCES Users(user_id) ON DELETE SET NULL
            )
            """
        ]
        
        for table in tables:
            cursor.execute(table)
            
        # Ensure default admin exists
        cursor.execute("SELECT * FROM Users WHERE username = 'admin'")
        if not cursor.fetchone():
            cursor.execute("INSERT INTO Users (username, user_password, role) VALUES ('admin', 'admin123', 'admin')")
            
        # Ensure default cashier exists
        cursor.execute("SELECT * FROM Users WHERE username = 'cashier'")
        if not cursor.fetchone():
            cursor.execute("INSERT INTO Users (username, user_password, role) VALUES ('cashier', 'cashier123', 'cashier')")

        conn.commit()
        conn.close()
        print("Database setup complete.")

# Define custom template filter for converting rows to dicts if needed, 
# though we will handle this in python code.
@app.template_filter('tojson_safe')
def tojson_safe(value):
    return value

# Helpers
def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            flash('Please login to access this page', 'error')
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function

def admin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            flash('Please login to access this page', 'error')
            return redirect(url_for('login'))
        if session.get('role') != 'admin':
            flash('Admin access required', 'error')
            return redirect(url_for('dashboard'))
        return f(*args, **kwargs)
    return decorated_function

def log_stock_change(product_id, quantity_changed, user_id):
    conn = get_connection()
    if conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO Inventory_Stock_Log (Product_id, Quantity_Changed, Change_Date, Updated_by)
            VALUES (?, ?, GETDATE(), ?)
        """, (product_id, quantity_changed, user_id))
        conn.close()

# Routes
@app.route('/')
@login_required
def dashboard():
    conn = get_connection()
    stats = {}
    if conn:
        cursor = conn.cursor()
        
        # Today's sales
        cursor.execute("""
            SELECT ISNULL(SUM(Net_Amount), 0), COUNT(*)
            FROM Invoice
            WHERE CAST(Invoice_date AS DATE) = CAST(GETDATE() AS DATE)
        """)
        row = cursor.fetchone()
        stats['today_sales'] = float(row[0]) if row[0] else 0
        stats['today_invoices'] = row[1]
        
        # Total stats
        cursor.execute("SELECT COUNT(*) FROM Product")
        stats['total_products'] = cursor.fetchone()[0]
        
        cursor.execute("SELECT COUNT(*) FROM Product WHERE Quantity_In_Stock <= Reorder_Level")
        stats['low_stock_count'] = cursor.fetchone()[0]
        
        # Best sellers
        cursor.execute("""
            SELECT TOP 5 p.Name, SUM(ii.Quantity) as total_sold, p.Product_id
            FROM Invoice_Items ii
            JOIN Invoice i ON ii.Invoice_id = i.Invoice_id
            JOIN Product p ON ii.Product_id = p.Product_id
            WHERE i.Invoice_date >= DATEADD(day, -7, GETDATE())
            GROUP BY p.Product_id, p.Name
            ORDER BY total_sold DESC
        """)
        stats['best_sellers'] = [list(row) for row in cursor.fetchall()]
        
        # Recent invoices
        cursor.execute("""
            SELECT TOP 5 Invoice_id, Customer_name, Invoice_date, Net_Amount
            FROM Invoice
            ORDER BY Invoice_id DESC
        """)
        stats['recent_invoices'] = [list(row) for row in cursor.fetchall()]
        
        # Chart data
        cursor.execute("""
            SELECT CAST(Invoice_date AS DATE) as sale_date, SUM(Net_Amount) as total
            FROM Invoice
            WHERE Invoice_date >= DATEADD(day, -7, GETDATE())
            GROUP BY CAST(Invoice_date AS DATE)
            ORDER BY sale_date
        """)
        stats['daily_sales_chart'] = [list(row) for row in cursor.fetchall()]
        
        # Calculate max sale for chart scaling
        max_sale = 1
        for day in stats['daily_sales_chart']:
            if day[1] > max_sale:
                max_sale = day[1]
        stats['max_sale'] = max_sale
        
        conn.close()
        
    return render_template('dashboard.html', stats=stats)

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        
        conn = get_connection()
        if conn:
            cursor = conn.cursor()
            cursor.execute("SELECT user_id, username, role FROM Users WHERE username = ? AND user_password = ?", 
                          (username, password))
            user = cursor.fetchone()
            conn.close()
            
            if user:
                session['user_id'] = user[0]
                session['username'] = user[1]
                session['role'] = user[2]
                flash('Login successful!', 'success')
                return redirect(url_for('dashboard'))
            else:
                flash('Invalid username or password', 'error')
                
    return render_template('login.html')

@app.route('/logout')
def logout():
    session.clear()
    flash('Logged out successfully', 'success')
    return redirect(url_for('login'))

# Billing
@app.route('/billing', methods=['GET', 'POST'])
@login_required
def billing():
    if request.method == 'POST':
        try:
            customer_name = request.form.get('customer_name', 'Walk-in Customer')
            payment_method = request.form.get('payment_method', 'Cash')
            product_ids = request.form.getlist('product_id[]')
            quantities = request.form.getlist('quantity[]')
            discounts = request.form.getlist('discount[]')  # Get manual discounts
            
            if not product_ids:
                flash('Cart is empty!', 'error')
                return redirect(url_for('billing'))

            conn = get_connection()
            if not conn:
                raise Exception("Database connection failed")
                
            cursor = conn.cursor()
            
            # Calculate totals
            total_amount = 0
            total_discount_amount = 0
            cart_data = []
            
            for pid, qty, manual_discount in zip(product_ids, quantities, discounts):
                if not pid or not qty: continue
                
                cursor.execute("SELECT Product_id, Unit_price, Discount, Quantity_In_Stock FROM Product WHERE Product_id = ?", (pid,))
                prod = cursor.fetchone()
                
                if prod:
                    qty = int(qty)
                    if qty > prod[3]:
                        raise Exception(f"Insufficient stock for product ID {pid}")
                        
                    price = float(prod[1])
                    # Use manual discount if provided, otherwise use product default discount
                    discount = float(manual_discount or 0)
                    
                    item_subtotal = price * qty
                    discount_amount = item_subtotal * (discount / 100)
                    line_total = item_subtotal - discount_amount
                    
                    total_amount += item_subtotal
                    total_discount_amount += discount_amount
                    
                    cart_data.append({
                        'pid': pid,
                        'qty': qty,
                        'price': price,
                        'discount': discount,
                        'discount_amount': discount_amount,
                        'total': line_total
                    })

            # Calculate tax on amount after discount
            after_discount = total_amount - total_discount_amount
            tax = after_discount * 0.085
            net_amount = after_discount + tax
            
            # Insert Invoice
            cursor.execute("""
                INSERT INTO Invoice (Customer_name, User_id, Invoice_date, Total_Amount, Discount, Tax, Net_Amount, Payment_Method)
                OUTPUT INSERTED.Invoice_id
                VALUES (?, ?, GETDATE(), ?, ?, ?, ?, ?)
            """, (customer_name, session['user_id'], total_amount, total_discount_amount, tax, net_amount, payment_method))
            
            invoice_id = cursor.fetchone()[0]
            
            # Insert Items & Update Stock
            for item in cart_data:
                cursor.execute("""
                    INSERT INTO Invoice_Items (Invoice_id, Product_id, Quantity, Unit_price, Subtotal)
                    VALUES (?, ?, ?, ?, ?)
                """, (invoice_id, item['pid'], item['qty'], item['price'], item['total']))
                
                cursor.execute("UPDATE Product SET Quantity_In_Stock = Quantity_In_Stock - ? WHERE Product_id = ?", 
                             (item['qty'], item['pid']))
                
                log_stock_change(item['pid'], -item['qty'], session['user_id'])
                
            conn.close()
            flash('Invoice generated successfully!', 'success')
            return redirect(url_for('view_invoice', invoice_id=invoice_id))
            
        except Exception as e:
            flash(f'Error: {str(e)}', 'error')
            return redirect(url_for('billing'))

    # GET request
    conn = get_connection()
    products = []
    if conn:
        cursor = conn.cursor()
        cursor.execute("SELECT Product_id, Name, Unit_price, Quantity_In_Stock, ISNULL(Discount, 0) as Discount FROM Product WHERE Quantity_In_Stock > 0 ORDER BY Name")
        # Convert to list and ensure Decimals are floats for JSON
        rows = cursor.fetchall()
        for row in rows:
            r = list(row)
            r[2] = float(r[2]) # Unit_price
            r[4] = float(r[4]) # Discount
            products.append(r)
        conn.close()
        
    return render_template('billing.html', products=products)

@app.route('/invoice/<int:invoice_id>')
@login_required
def view_invoice(invoice_id):
    conn = get_connection()
    invoice = None
    items = []
    if conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT i.Invoice_id, i.Customer_name, i.Invoice_date, i.Net_Amount, i.Tax, i.Total_Amount, i.Net_Amount, i.Payment_Method, u.username
            FROM Invoice i
            LEFT JOIN Users u ON i.User_id = u.user_id
            WHERE i.Invoice_id = ?
        """, (invoice_id,))
        invoice = cursor.fetchone() # This is a Row object, templates handle rows fine (except for tojson)
        
        cursor.execute("""
            SELECT p.Name, ii.Quantity, ii.Unit_price, ii.Subtotal 
            FROM Invoice_Items ii
            JOIN Product p ON ii.Product_id = p.Product_id
            WHERE ii.Invoice_id = ?
        """, (invoice_id,))
        items = cursor.fetchall()
        conn.close()
    return render_template('invoice_view.html', invoice=invoice, items=items)

@app.route('/invoices')
@login_required
def invoices():
    conn = get_connection()
    invoices = []
    if conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT i.Invoice_id, i.Customer_name, i.Invoice_date, i.Net_Amount, i.Payment_Method, u.username 
            FROM Invoice i 
            LEFT JOIN Users u ON i.User_id = u.user_id 
            ORDER BY i.Invoice_id DESC
        """)
        invoices = cursor.fetchall()
        conn.close()
    return render_template('invoices.html', invoices=invoices)

# Products (Admin)
@app.route('/products')
@admin_required
def products():
    conn = get_connection()
    products = []
    categories = []
    suppliers = []
    if conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT p.Product_id, p.Name, p.Description, c.Category_name, s.Supplier_name, 
                   p.Unit_price, p.Quantity_In_Stock, p.Reorder_Level, ISNULL(p.Discount, 0),
                   p.Category_id, p.Supplier_id
            FROM Product p
            LEFT JOIN Category c ON p.Category_id = c.Category_id
            LEFT JOIN Supplier s ON p.Supplier_id = s.Supplier_id
            ORDER BY p.Product_id DESC
        """)
        # Convert to list and ensure Decimals are floats for JSON
        rows = cursor.fetchall()
        for row in rows:
            r = list(row)
            r[5] = float(r[5]) # Unit_price
            r[8] = float(r[8]) # Discount
            products.append(r)
        
        cursor.execute("SELECT Category_id, Category_name FROM Category")
        categories = cursor.fetchall()
        
        cursor.execute("SELECT Supplier_id, Supplier_name FROM Supplier")
        suppliers = cursor.fetchall()
        conn.close()
    return render_template('products.html', products=products, categories=categories, suppliers=suppliers)

@app.route('/products/add', methods=['POST'])
@admin_required
def add_product():
    if request.method == 'POST':
        try:
            conn = get_connection()
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO Product (Name, Description, Category_id, Supplier_id, Unit_price, Quantity_In_Stock, Reorder_Level, Discount)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                request.form.get('name'),
                request.form.get('description'),
                request.form.get('category_id'),
                request.form.get('supplier_id'),
                request.form.get('unit_price'),
                request.form.get('quantity'),
                request.form.get('reorder_level', 10),
                request.form.get('discount', 0)
            ))
            conn.close()
            flash('Product added successfully', 'success')
        except Exception as e:
            flash(f'Error: {str(e)}', 'error')
    return redirect(url_for('products'))

@app.route('/products/edit/<int:id>', methods=['POST'])
@admin_required
def edit_product(id):
    try:
        conn = get_connection()
        cursor = conn.cursor()
        
        # Check for stock change to log it
        cursor.execute("SELECT Quantity_In_Stock FROM Product WHERE Product_id = ?", (id,))
        old_qty = cursor.fetchone()[0]
        new_qty = int(request.form.get('quantity'))
        
        cursor.execute("""
            UPDATE Product SET Name=?, Description=?, Category_id=?, Supplier_id=?, Unit_price=?, 
            Quantity_In_Stock=?, Reorder_Level=?, Discount=? WHERE Product_id=?
        """, (
            request.form.get('name'),
            request.form.get('description'),
            request.form.get('category_id'),
            request.form.get('supplier_id'),
            request.form.get('unit_price'),
            new_qty,
            request.form.get('reorder_level'),
            request.form.get('discount'),
            id
        ))
        
        if new_qty != old_qty:
            log_stock_change(id, new_qty - old_qty, session['user_id'])
            
        conn.close()
        flash('Product updated successfully', 'success')
    except Exception as e:
        flash(f'Error: {str(e)}', 'error')
    return redirect(url_for('products'))

@app.route('/products/delete/<int:id>')
@admin_required
def delete_product(id):
    try:
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM Product WHERE Product_id = ?", (id,))
        conn.close()
        flash('Product deleted', 'success')
    except Exception as e:
        flash(f'Error: {str(e)}', 'error')
    return redirect(url_for('products'))

# Categories
@app.route('/categories')
@admin_required
def categories():
    conn = get_connection()
    categories = []
    category_products = {}
    if conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT c.Category_id, c.Category_name, c.Description, COUNT(p.Product_id) as product_count
            FROM Category c
            LEFT JOIN Product p ON c.Category_id = p.Category_id
            GROUP BY c.Category_id, c.Category_name, c.Description
            ORDER BY c.Category_id
        """)
        categories = cursor.fetchall()
        
        # Get products for each category
        for cat in categories:
            cursor.execute("""
                SELECT Product_id, Name, Unit_price, Quantity_In_Stock
                FROM Product
                WHERE Category_id = ?
                ORDER BY Name
            """, (cat[0],))
            products = cursor.fetchall()
            # Convert Row objects to lists and decimals to floats for JSON serialization
            product_list = []
            for row in products:
                product_list.append([
                    row[0],  # Product_id
                    row[1],  # Name
                    float(row[2]),  # Unit_price (convert decimal to float)
                    row[3]   # Quantity_In_Stock
                ])
            category_products[cat[0]] = product_list
        
        conn.close()
    return render_template('categories.html', categories=categories, category_products=category_products)

@app.route('/categories/add', methods=['POST'])
@admin_required
def add_category():
    try:
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("INSERT INTO Category (Category_name, Description) VALUES (?, ?)", 
                      (request.form.get('name'), request.form.get('description')))
        conn.close()
        flash('Category added', 'success')
    except Exception as e:
        flash(f'Error: {e}', 'error')
    return redirect(url_for('categories'))

@app.route('/categories/edit/<int:id>', methods=['POST'])
@admin_required
def edit_category(id):
    try:
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("UPDATE Category SET Category_name=?, Description=? WHERE Category_id=?", 
                      (request.form.get('name'), request.form.get('description'), id))
        conn.close()
        flash('Category updated', 'success')
    except Exception as e:
        flash(f'Error: {e}', 'error')
    return redirect(url_for('categories'))

@app.route('/categories/delete/<int:id>')
@admin_required
def delete_category(id):
    try:
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM Category WHERE Category_id = ?", (id,))
        conn.close()
        flash('Category deleted', 'success')
    except Exception as e:
        flash(f'Error: {e}', 'error')
    return redirect(url_for('categories'))

# Suppliers
@app.route('/suppliers')
@admin_required
def suppliers():
    conn = get_connection()
    suppliers = []
    supplier_products = {}
    if conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT s.Supplier_id, s.Supplier_name, s.Contact_number, s.Email, s.Address, COUNT(p.Product_id) as product_count
            FROM Supplier s
            LEFT JOIN Product p ON s.Supplier_id = p.Supplier_id
            GROUP BY s.Supplier_id, s.Supplier_name, s.Contact_number, s.Email, s.Address
            ORDER BY s.Supplier_id
        """)
        suppliers = cursor.fetchall()
        
        # Get products for each supplier
        for sup in suppliers:
            cursor.execute("""
                SELECT Product_id, Name, Unit_price, Quantity_In_Stock
                FROM Product
                WHERE Supplier_id = ?
                ORDER BY Name
            """, (sup[0],))
            products = cursor.fetchall()
            # Convert Row objects to lists and decimals to floats for JSON serialization
            product_list = []
            for row in products:
                product_list.append([
                    row[0],  # Product_id
                    row[1],  # Name
                    float(row[2]),  # Unit_price (convert decimal to float)
                    row[3]   # Quantity_In_Stock
                ])
            supplier_products[sup[0]] = product_list
        
        conn.close()
    return render_template('suppliers.html', suppliers=suppliers, supplier_products=supplier_products)

@app.route('/suppliers/add', methods=['POST'])
@admin_required
def add_supplier():
    try:
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("INSERT INTO Supplier (Supplier_name, Contact_number, Email, Address) VALUES (?, ?, ?, ?)", 
                      (request.form.get('name'), request.form.get('contact'), request.form.get('email'), request.form.get('address')))
        conn.close()
        flash('Supplier added', 'success')
    except Exception as e:
        flash(f'Error: {e}', 'error')
    return redirect(url_for('suppliers'))

@app.route('/suppliers/edit/<int:id>', methods=['POST'])
@admin_required
def edit_supplier(id):
    try:
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("UPDATE Supplier SET Supplier_name=?, Contact_number=?, Email=?, Address=? WHERE Supplier_id=?", 
                      (request.form.get('name'), request.form.get('contact'), request.form.get('email'), request.form.get('address'), id))
        conn.close()
        flash('Supplier updated', 'success')
    except Exception as e:
        flash(f'Error: {e}', 'error')
    return redirect(url_for('suppliers'))

@app.route('/suppliers/delete/<int:id>')
@admin_required
def delete_supplier(id):
    try:
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("DELETE FROM Supplier WHERE Supplier_id = ?", (id,))
        conn.close()
        flash('Supplier deleted', 'success')
    except Exception as e:
        flash(f'Error: {e}', 'error')
    return redirect(url_for('suppliers'))

# Stock Management
@app.route('/stock')
@admin_required
def stock_management():
    conn = get_connection()
    products = []
    logs = []
    if conn:
        cursor = conn.cursor()
        cursor.execute("SELECT Product_id, Name, Quantity_In_Stock, Reorder_Level FROM Product ORDER BY Name")
        products = cursor.fetchall()
        
        cursor.execute("""
            SELECT TOP 50 l.Log_id, p.Name, l.Quantity_Changed, l.Change_Date, u.username
            FROM Inventory_Stock_Log l
            JOIN Product p ON l.Product_id = p.Product_id
            LEFT JOIN Users u ON l.Updated_by = u.user_id
            ORDER BY l.Log_id DESC
        """)
        logs = cursor.fetchall()
        conn.close()
    return render_template('stock.html', products=products, stock_logs=logs)

@app.route('/stock/adjust/<int:id>', methods=['POST'])
@admin_required
def adjust_stock(id):
    try:
        adj = int(request.form.get('adjustment'))
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute("UPDATE Product SET Quantity_In_Stock = Quantity_In_Stock + ? WHERE Product_id = ?", (adj, id))
        log_stock_change(id, adj, session['user_id'])
        conn.close()
        flash('Stock adjusted', 'success')
    except Exception as e:
        flash(f'Error: {e}', 'error')
    return redirect(url_for('stock_management'))

@app.route('/auto-discount')
@admin_required
def auto_discount():
    try:
        conn = get_connection()
        cursor = conn.cursor()
        # Find top 3 best selling products
        cursor.execute("""
            SELECT TOP 3 p.Product_id
            FROM Invoice_Items ii
            JOIN Invoice i ON ii.Invoice_id = i.Invoice_id
            JOIN Product p ON ii.Product_id = p.Product_id
            WHERE i.Invoice_date >= DATEADD(day, -7, GETDATE())
            GROUP BY p.Product_id
            ORDER BY SUM(ii.Quantity) DESC
        """)
        top_products = [row[0] for row in cursor.fetchall()]
        
        if top_products:
            # First reset all discounts
            cursor.execute("UPDATE Product SET Discount = 0")
            # Apply 10% to top products
            placeholders = ','.join('?' * len(top_products))
            cursor.execute(f"UPDATE Product SET Discount = 10 WHERE Product_id IN ({placeholders})", top_products)
            flash(f'Applied 10% discount to {len(top_products)} best-selling products', 'success')
        else:
            flash('No sales data found to apply discounts', 'info')
            
        conn.close()
    except Exception as e:
        flash(f'Error: {e}', 'error')
    return redirect(url_for('dashboard'))

if __name__ == '__main__':
    setup_database() # Auto setup on start
    app.run(debug=True)
