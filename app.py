# app.py
"""
Advanced single-file ShopManager:
- Product CRUD
- Interactive sale/cart UI with product-name autocomplete (suitable for large catalogs)
- Server-side sale creation
- PDF receipt (ReportLab)
- Product lookup/search page
- Single-file, auto-creates templates/static files on first run

Run:
  pip install -r requirements.txt
  python app.py
"""
import os, uuid, math
from datetime import datetime, timedelta
from functools import wraps
from io import BytesIO
import json

from flask import (Flask, render_template, request, redirect, url_for,
                   flash, send_file, jsonify, abort)
from flask_sqlalchemy import SQLAlchemy
from flask_login import (LoginManager, login_user, logout_user, login_required,
                         current_user, UserMixin)
from werkzeug.security import generate_password_hash, check_password_hash
import pandas as pd
from reportlab.lib.pagesizes import A6, landscape
from reportlab.pdfgen import canvas
from reportlab.lib.units import mm

# ---------- CONFIG ----------
BASE_DIR = os.path.abspath(os.path.dirname(__file__))
TEMPLATES_DIR = os.path.join(BASE_DIR, 'templates')
STATIC_DIR = os.path.join(BASE_DIR, 'static')
DB_PATH = os.path.join(BASE_DIR, 'store.db')
SECRET_KEY = os.environ.get('SECRET_KEY', 'dev-secret-change-me')

os.makedirs(TEMPLATES_DIR, exist_ok=True)
os.makedirs(STATIC_DIR, exist_ok=True)
os.makedirs(os.path.join(STATIC_DIR, 'css'), exist_ok=True)
os.makedirs(os.path.join(STATIC_DIR, 'js'), exist_ok=True)

app = Flask(__name__, template_folder=TEMPLATES_DIR, static_folder=STATIC_DIR)
app.config['SECRET_KEY'] = SECRET_KEY
app.config['SQLALCHEMY_DATABASE_URI'] = f"sqlite:///{DB_PATH}"
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
db = SQLAlchemy(app)
login = LoginManager(app)
login.login_view = 'login'

# ---------- HELPERS & MODELS ----------
def gen_id(prefix):
    return f"{prefix}-{uuid.uuid4().hex[:8]}"

class RoleEnum:
    ADMIN = "admin"
    CASHIER = "cashier"

class SubscriptionStatus:
    ACTIVE = "active"
    EXPIRED = "expired"
    CANCELLED = "cancelled"

class User(UserMixin, db.Model):
    __tablename__ = 'users'
    user_id = db.Column(db.String, primary_key=True, default=lambda: gen_id("U"))
    name = db.Column(db.String(100))
    email = db.Column(db.String(200), unique=True, index=True, nullable=False)
    password_hash = db.Column(db.String(200), nullable=False)
    role = db.Column(db.String(20), default=RoleEnum.CASHIER)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    subscription = db.relationship('Subscription', uselist=False, backref='user')
    def get_id(self): return self.user_id
    def set_password(self, password): self.password_hash = generate_password_hash(password)
    def check_password(self, password): return check_password_hash(self.password_hash, password)

class Subscription(db.Model):
    __tablename__ = 'subscriptions'
    subscription_id = db.Column(db.String, primary_key=True, default=lambda: gen_id("SUB"))
    user_id = db.Column(db.String, db.ForeignKey('users.user_id'), nullable=False)
    plan = db.Column(db.String(50), nullable=False)
    start_date = db.Column(db.DateTime, default=datetime.utcnow)
    end_date = db.Column(db.DateTime, nullable=False)
    status = db.Column(db.String(20), default=SubscriptionStatus.ACTIVE)
    def is_active(self):
        now = datetime.utcnow()
        return self.status == SubscriptionStatus.ACTIVE and self.end_date >= now
    def days_left(self):
        delta = self.end_date - datetime.utcnow()
        return max(delta.days, 0)

class Product(db.Model):
    __tablename__ = 'products'
    product_id = db.Column(db.String, primary_key=True, default=lambda: gen_id("P"))
    name = db.Column(db.String(200), nullable=False, index=True)
    price = db.Column(db.Float, nullable=False)
    purchase_price = db.Column(db.Float, nullable=True)
    quantity_in_stock = db.Column(db.Integer, default=0, index=True)
    category = db.Column(db.String(100))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

class Sale(db.Model):
    __tablename__ = 'sales'
    sale_id = db.Column(db.String, primary_key=True, default=lambda: gen_id("S"))
    sale_datetime = db.Column(db.DateTime, default=datetime.utcnow)
    total_price = db.Column(db.Float, nullable=False)
    total_cost = db.Column(db.Float, nullable=True)
    cashier_id = db.Column(db.String, db.ForeignKey('users.user_id'), nullable=True)
    items = db.relationship('SaleItem', backref='sale', cascade='all, delete-orphan')

class SaleItem(db.Model):
    __tablename__ = 'sale_items'
    id = db.Column(db.Integer, primary_key=True)
    sale_id = db.Column(db.String, db.ForeignKey('sales.sale_id'))
    product_id = db.Column(db.String, db.ForeignKey('products.product_id'))
    product_name = db.Column(db.String(200))
    quantity_sold = db.Column(db.Integer, nullable=False)
    unit_price = db.Column(db.Float, nullable=False)
    unit_cost = db.Column(db.Float, nullable=True)
    line_total = db.Column(db.Float, nullable=False)

with app.app_context():
    db.create_all()

# ---------- LOGIN ----------
@login.user_loader
def load_user(user_id):
    return User.query.get(user_id)

def subscription_required(f):
    @wraps(f)
    def wrapped(*args, **kwargs):
        sub = getattr(current_user, 'subscription', None)
        if not sub or not sub.is_active():
            flash("This feature requires an active subscription. You get a free 7-day trial on registration.", "warning")
            return redirect(url_for('subscription'))
        return f(*args, **kwargs)
    return wrapped

# ---------- TEMPLATES & STATIC AUTO-BUILDER ----------
# (templates below — kept minimal but complete)
def ensure_files():
    files = {
        'base.html': BASE_HTML,
        'dashboard.html': DASHBOARD_HTML,
        'products.html': PRODUCTS_HTML,
        'product_form.html': PRODUCT_FORM_HTML,
        'product_lookup.html': PRODUCT_LOOKUP_HTML,
        'sales.html': SALES_HTML,
        'sale_form.html': SALE_FORM_HTML,  # enhanced interactive cart
        'invoice.html': INVOICE_HTML,
        'login.html': LOGIN_HTML,
        'register.html': REGISTER_HTML,
        'subscription.html': SUBSCRIPTION_HTML
    }
    for name, content in files.items():
        path = os.path.join(TEMPLATES_DIR, name)
        if not os.path.exists(path):
            with open(path, 'w', encoding='utf-8') as f:
                f.write(content)
    # css and js
    css_path = os.path.join(STATIC_DIR, 'css', 'custom.css')
    if not os.path.exists(css_path):
        with open(css_path, 'w', encoding='utf-8') as f:
            f.write(CSS_CONTENT)
    js_path = os.path.join(STATIC_DIR, 'js', 'sale_cart.js')
    if not os.path.exists(js_path):
        with open(js_path, 'w', encoding='utf-8') as f:
            f.write(SALE_CART_JS)
    dashboard_js = os.path.join(STATIC_DIR, 'js', 'dashboard.js')
    if not os.path.exists(dashboard_js):
        with open(dashboard_js, 'w', encoding='utf-8') as f:
            f.write(DASHBOARD_JS)

# ---------- TEMPLATE STRINGS ----------
BASE_HTML = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>ShopManager</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.2/dist/css/bootstrap.min.css" rel="stylesheet">
<script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
<link rel="stylesheet" href="{{ url_for('static', filename='css/custom.css') }}"></head><body>
<nav class="navbar navbar-expand-lg navbar-dark bg-primary"><div class="container-fluid">
<a class="navbar-brand" href="{{ url_for('dashboard') }}">ShopManager</a>
<div class="d-flex">
{% if current_user.is_authenticated %}
  <span class="navbar-text me-3 text-white">Hi, {{ current_user.name }}</span>
  <a class="btn btn-outline-light btn-sm me-2" href="{{ url_for('subscription') }}">Subscription</a>
  <a class="btn btn-light btn-sm" href="{{ url_for('logout') }}">Logout</a>
{% else %}
  <a class="btn btn-light btn-sm" href="{{ url_for('login') }}">Login</a>
{% endif %}
</div></div></nav>
<div class="container-fluid"><div class="row">
<nav class="col-md-2 bg-light sidebar py-3">
<ul class="nav flex-column">
<li class="nav-item"><a class="nav-link" href="{{ url_for('dashboard') }}">Dashboard</a></li>
<li class="nav-item"><a class="nav-link" href="{{ url_for('products') }}">Products</a></li>
<li class="nav-item"><a class="nav-link" href="{{ url_for('product_lookup') }}">Product Lookup</a></li>
<li class="nav-item"><a class="nav-link" href="{{ url_for('sales') }}">Sales / Billing</a></li>
<li class="nav-item"><a class="nav-link" href="{{ url_for('export_products') }}">Export Products</a></li>
<li class="nav-item"><a class="nav-link" href="{{ url_for('export_sales') }}">Export Sales</a></li>
</ul></nav>
<main class="col-md-10 py-4">
{% with messages = get_flashed_messages(with_categories=true) %}
  {% if messages %}
    {% for cat, msg in messages %}
      <div class="alert alert-{{ cat }} alert-dismissible fade show" role="alert">{{ msg }}
        <button type="button" class="btn-close" data-bs-dismiss="alert"></button>
      </div>
    {% endfor %}
  {% endif %}
{% endwith %}
{% block content %}{% endblock %}
</main></div></div>
<script src="https://cdn.jsdelivr.net/npm/bootstrap@5.3.2/dist/js/bootstrap.bundle.min.js"></script>
<script src="{{ url_for('static', filename='js/dashboard.js') }}"></script>
</body></html>"""

DASHBOARD_HTML = """{% extends "base.html" %}{% block content %}
<h2>Dashboard</h2>
<div class="row">
  <div class="col-md-3"><div class="card mb-3 p-3"><h6>Revenue (Total)</h6><h3>₹ {{ '%.2f'|format(total_revenue or 0.0) }}</h3>
  <small class="text-muted">Profit: ₹ {{ '%.2f'|format(total_profit or 0.0) }}</small></div></div>
  <div class="col-md-3"><div class="card mb-3 p-3"><h6>Items Sold</h6><h3>{{ total_items_sold or 0 }}</h3>
  <small class="text-muted">Total bills: {{ total_bills or 0 }}</small></div></div>
  <div class="col-md-6"><div class="card p-3"><h6>Low Stock</h6>
    {% if low_stock %}<ul>{% for p in low_stock %}<li>{{ p.name }} — {{ p.quantity_in_stock }}</li>{% endfor %}</ul>{% else %}<p>No low stock items</p>{% endif %}
  </div></div>
</div>
<div class="row mt-3">
  <div class="col-md-6"><div class="card p-3"><h6>Sales Trend (Last 30 days)</h6><canvas id="trendChart"></canvas></div></div>
  <div class="col-md-6"><div class="card p-3"><h6>Best Selling Products</h6><canvas id="bestChart"></canvas></div></div>
</div>
<script>
const trendDays = {{ trend_days|tojson }}; const trendValues = {{ trend_values|tojson }};
const bestLabels = {{ best_labels|tojson }}; const bestValues = {{ best_values|tojson }};
</script>
{% endblock %}"""

PRODUCTS_HTML = """{% extends "base.html" %}{% block content %}
<h2>Products</h2><a href="{{ url_for('add_product') }}" class="btn btn-primary mb-3">Add Product</a>
<table class="table table-striped"><thead><tr><th>SKU</th><th>Name</th><th>Price</th><th>Stock</th><th>Category</th><th>Actions</th></tr></thead><tbody>
{% for p in products %}<tr>
<td>{{ p.product_id }}</td><td>{{ p.name }}</td><td>₹ {{ '%.2f'|format(p.price) }}</td>
<td>{{ p.quantity_in_stock }}</td><td>{{ p.category or '-' }}</td>
<td><a class="btn btn-sm btn-secondary" href="{{ url_for('edit_product', product_id=p.product_id) }}">Edit</a>
<form style="display:inline" method="post" action="{{ url_for('delete_product', product_id=p.product_id) }}">
<button class="btn btn-sm btn-danger" onclick="return confirm('Delete?')">Delete</button></form></td></tr>{% endfor %}
</tbody></table>{% endblock %}"""

PRODUCT_FORM_HTML = """{% extends "base.html" %}{% block content %}
<h2>{{ action }} Product</h2>
<form method="post">
  <div class="mb-3"><label>Name</label><input class="form-control" name="name" required value="{{ product.name if product else '' }}"></div>
  <div class="mb-3"><label>Price</label><input class="form-control" name="price" type="number" step="0.01" required value="{{ product.price if product else '' }}"></div>
  <div class="mb-3"><label>Purchase Price (optional)</label><input class="form-control" name="purchase_price" type="number" step="0.01" value="{{ product.purchase_price if product and product.purchase_price is not none else '' }}"></div>
  <div class="mb-3"><label>Quantity</label><input class="form-control" name="quantity_in_stock" type="number" required value="{{ product.quantity_in_stock if product else 0 }}"></div>
  <div class="mb-3"><label>Category</label><input class="form-control" name="category" value="{{ product.category if product else '' }}"></div>
  <button class="btn btn-primary">{{ action }}</button> <a href="{{ url_for('products') }}" class="btn btn-secondary">Cancel</a>
</form>{% endblock %}"""

PRODUCT_LOOKUP_HTML = """{% extends "base.html" %}{% block content %}
<h2>Product Lookup</h2>
<div class="mb-3"><input id="lookup" class="form-control" placeholder="Type product name and press Search (e.g., pen, book)"></div>
<button onclick="doSearch()" class="btn btn-primary mb-3">Search</button>
<div id="results"></div>
<script>
async function doSearch(){
  const q = document.getElementById('lookup').value.trim();
  if(!q){ alert('Enter product name'); return; }
  const res = await fetch('/api/products?q='+encodeURIComponent(q)+'&limit=50');
  const data = await res.json();
  const container = document.getElementById('results'); container.innerHTML='';
  if(data.length===0){ container.innerHTML='<p>No product found</p>'; return; }
  const table = document.createElement('table'); table.className='table table-sm';
  const thead = document.createElement('thead'); thead.innerHTML='<tr><th>Name</th><th>SKU</th><th>Stock</th><th>Price</th></tr>';
  table.appendChild(thead);
  const tbody = document.createElement('tbody');
  data.forEach(p=>{
    const tr=document.createElement('tr');
    tr.innerHTML=`<td>${p.name}</td><td>${p.product_id}</td><td>${p.quantity_in_stock}</td><td>₹ ${p.price.toFixed(2)}</td>`;
    tbody.appendChild(tr);
  });
  table.appendChild(tbody); container.appendChild(table);
}
</script>
{% endblock %}"""

SALES_HTML = """{% extends "base.html" %}{% block content %}
<h2>Sales / Billing</h2><a href="{{ url_for('new_sale') }}" class="btn btn-primary mb-3">New Sale</a>
<table class="table table-striped"><thead><tr><th>Sale ID</th><th>Date</th><th>Total</th><th>Actions</th></tr></thead><tbody>
{% for s in sales %}<tr><td>{{ s.sale_id }}</td><td>{{ s.sale_datetime }}</td><td>₹ {{ '%.2f'|format(s.total_price) }}</td>
<td><a class="btn btn-sm btn-outline-primary" href="{{ url_for('invoice', sale_id=s.sale_id) }}">Invoice</a></td></tr>{% endfor %}</tbody></table>{% endblock %}"""

# Enhanced sale form: product search autocomplete + cart + totals + submit JSON cart
SALE_FORM_HTML = """{% extends "base.html" %}{% block content %}
<h2>Create Sale / Invoice</h2>
<div class="row mb-3">
  <div class="col-md-6">
    <input id="product_search" class="form-control" placeholder="Search product by name (type & press Enter or click Add)">
    <div class="small text-muted mt-1">Autocomplete: type 'pen' or 'book', press Enter to add (or click item).</div>
    <div id="suggestions" class="list-group mt-1"></div>
  </div>
  <div class="col-md-6">
    <button class="btn btn-secondary" onclick="clearCart()">Clear Cart</button>
  </div>
</div>

<form id="saleForm" method="post" action="{{ url_for('new_sale') }}">
  <input type="hidden" name="cart_json" id="cart_json">
  <div class="table-responsive">
  <table class="table table-bordered" id="cart_table">
    <thead><tr><th>Product</th><th>Unit Price</th><th>Qty</th><th>Line Total</th><th></th></tr></thead>
    <tbody id="cart_body"></tbody>
    <tfoot>
      <tr><td colspan="3" class="text-end"><strong>Total:</strong></td><td id="cart_total">₹ 0.00</td><td></td></tr>
    </tfoot>
  </table>
  </div>
  <button type="button" class="btn btn-success" onclick="submitSale()">Create Sale & Save</button>
  <a href="{{ url_for('sales') }}" class="btn btn-secondary">Cancel</a>
</form>

<script src="{{ url_for('static', filename='js/sale_cart.js') }}"></script>
{% endblock %}"""

INVOICE_HTML = """{% extends "base.html" %}{% block content %}
<h2>Invoice: {{ sale.sale_id }}</h2>
<p>Date: {{ sale.sale_datetime }}</p>
<table class="table"><thead><tr><th>Product</th><th>Qty</th><th>Unit</th><th>Line Total</th></tr></thead>
<tbody>{% for it in items %}<tr><td>{{ it.product_name }}</td><td>{{ it.quantity_sold }}</td><td>₹ {{ '%.2f'|format(it.unit_price) }}</td><td>₹ {{ '%.2f'|format(it.line_total) }}</td></tr>{% endfor %}</tbody></table>
<h4>Total: ₹ {{ '%.2f'|format(sale.total_price) }}</h4>
<a class="btn btn-primary" href="{{ url_for('invoice_pdf', sale_id=sale.sale_id) }}">Download PDF Receipt</a>
{% endblock %}"""

LOGIN_HTML = """{% extends "base.html" %}{% block content %}
<h2>Login</h2>
<form method="post">
  <div class="mb-3"><label>Email</label><input class="form-control" name="email" required></div>
  <div class="mb-3"><label>Password</label><input class="form-control" name="password" type="password" required></div>
  <button class="btn btn-primary">Login</button> <a href="{{ url_for('register') }}" class="btn btn-link">Register</a>
</form>{% endblock %}"""

REGISTER_HTML = """{% extends "base.html" %}{% block content %}
<h2>Register</h2>
<form method="post">
  <div class="mb-3"><label>Name</label><input class="form-control" name="name" required></div>
  <div class="mb-3"><label>Email</label><input class="form-control" name="email" type="email" required></div>
  <div class="mb-3"><label>Password</label><input class="form-control" name="password" type="password" required></div>
  <div class="mb-3"><label>Role</label><select name="role" class="form-control"><option value="cashier" selected>Cashier</option><option value="admin">Admin</option></select></div>
  <button class="btn btn-success">Register</button>
</form>{% endblock %}"""

SUBSCRIPTION_HTML = """{% extends "base.html" %}{% block content %}
<h2>Subscription</h2>
{% if subscription %}
  <p>Plan: {{ subscription.plan }}</p>
  <p>Start: {{ subscription.start_date }}</p>
  <p>End: {{ subscription.end_date }}</p>
  <p>Status: {{ subscription.status }}</p>
  <p>Days left: {{ subscription.days_left() }}</p>
{% else %}
  <p>No subscription found. Contact admin to activate a plan.</p>
{% endif %}
{% endblock %}"""

CSS_CONTENT = """body { font-family: system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial; } .sidebar { min-height: 100vh; } #suggestions { max-height: 200px; overflow:auto; }"""

# JS for cart operations: autocomplete + cart UI + submit JSON
SALE_CART_JS = """
let CART = []; // {product_id, name, unit_price, qty, line_total}
const SUGGEST_LIMIT = 20;
const suggestionsEl = document.getElementById('suggestions');
const searchInput = document.getElementById('product_search');

async function fetchSuggestions(q){
  if(!q) return [];
  const res = await fetch('/api/products?q='+encodeURIComponent(q)+'&limit='+SUGGEST_LIMIT);
  return await res.json();
}

searchInput.addEventListener('keyup', async (e)=>{
  const q = e.target.value.trim();
  if(e.key === 'Enter'){ // add first suggestion or exact match
    e.preventDefault();
    const list = await fetchSuggestions(q);
    if(list.length>0){ addProductToCart(list[0]); searchInput.value=''; suggestionsEl.innerHTML=''; }
    return;
  }
  if(q.length<1){ suggestionsEl.innerHTML=''; return; }
  const list = await fetchSuggestions(q);
  suggestionsEl.innerHTML = '';
  list.forEach(p=>{
    const a = document.createElement('a'); a.href='#'; a.className='list-group-item list-group-item-action';
    a.textContent = p.name + ' (₹' + p.price.toFixed(2) + ', stock:' + p.quantity_in_stock + ')';
    a.onclick = (ev)=>{ ev.preventDefault(); addProductToCart(p); searchInput.value=''; suggestionsEl.innerHTML=''; };
    suggestionsEl.appendChild(a);
  });
});

function addProductToCart(p){
  const existing = CART.find(x=> x.product_id === p.product_id);
  if(existing){ existing.qty += 1; existing.line_total = existing.qty * existing.unit_price; }
  else { CART.push({product_id: p.product_id, name: p.name, unit_price: Number(p.price), qty: 1, line_total: Number(p.price)}); }
  renderCart();
}

function renderCart(){
  const tbody = document.getElementById('cart_body'); tbody.innerHTML='';
  let total = 0;
  CART.forEach((it, idx)=>{
    const tr = document.createElement('tr');
    tr.innerHTML = `<td>${it.name}</td><td>₹ ${it.unit_price.toFixed(2)}</td>
      <td><input type="number" min="1" class="form-control qty-input" data-idx="${idx}" value="${it.qty}" style="width:100px"></td>
      <td>₹ ${it.line_total.toFixed(2)}</td>
      <td><button class="btn btn-sm btn-danger" data-idx="${idx}">Remove</button></td>`;
    tbody.appendChild(tr);
    total += it.line_total;
  });
  document.getElementById('cart_total').textContent = '₹ ' + total.toFixed(2);
  attachCartEvents();
}

function attachCartEvents(){
  document.querySelectorAll('.qty-input').forEach(inp=>{
    inp.onchange = (e)=>{ const idx = e.target.dataset.idx; let v = parseInt(e.target.value)||1; CART[idx].qty = v; CART[idx].line_total = CART[idx].unit_price * v; renderCart(); };
  });
  document.querySelectorAll('button.btn-danger').forEach(btn=>{
    btn.onclick = (e)=>{ const idx = e.target.dataset.idx; CART.splice(idx,1); renderCart(); };
  });
}

function clearCart(){ CART = []; renderCart(); }

function submitSale(){
  if(CART.length===0){ alert('Cart empty'); return; }
  const payload = CART.map(x=> ({product_id:x.product_id, qty:x.qty}) );
  // set hidden field and post
  document.getElementById('cart_json').value = JSON.stringify(payload);
  document.getElementById('saleForm').submit();
}
"""

# small dashboard js
DASHBOARD_JS = """document.addEventListener('DOMContentLoaded', function() {
  try { const trendCtx = document.getElementById('trendChart')?.getContext('2d');
    if(trendCtx && typeof trendDays !== 'undefined'){ new Chart(trendCtx,{type:'line',data:{labels:trendDays,datasets:[{label:'Revenue',data:trendValues,fill:true,tension:0.25}]},options:{responsive:true,scales:{y:{beginAtZero:true}}}}); }
  } catch(e){ console.error(e); }
  try { const bestCtx = document.getElementById('bestChart')?.getContext('2d');
    if(bestCtx && typeof bestLabels !== 'undefined'){ new Chart(bestCtx,{type:'bar',data:{labels:bestLabels,datasets:[{label:'Units sold',data:bestValues}]},options:{responsive:true,scales:{y:{beginAtZero:true}}}}); }
  } catch(e){ console.error(e); }
});"""

ensure_files()

# ---------- API endpoints for product search (fast for large catalogs) ----------
@app.route('/api/products')
@login_required
def api_products():
    q = request.args.get('q','').strip()
    limit = min(int(request.args.get('limit',20)), 200)
    if not q:
        return jsonify([])
    # case-insensitive search: use ilike for sqlite too
    pattern = f"%{q}%"
    results = Product.query.filter(Product.name.ilike(pattern)).order_by(Product.name).limit(limit).all()
    out = [{'product_id': p.product_id, 'name': p.name, 'price': p.price, 'quantity_in_stock': p.quantity_in_stock, 'category': p.category} for p in results]
    return jsonify(out)

# ---------- Normal routes ----------
@app.route('/')
@login_required
def dashboard():
    total_revenue = db.session.query(db.func.coalesce(db.func.sum(Sale.total_price),0.0)).scalar()
    total_cost = db.session.query(db.func.coalesce(db.func.sum(Sale.total_cost),0.0)).scalar()
    total_profit = (total_revenue or 0.0) - (total_cost or 0.0)
    total_items_sold = db.session.query(db.func.coalesce(db.func.sum(SaleItem.quantity_sold),0)).scalar()
    total_bills = db.session.query(db.func.count(Sale.sale_id)).scalar()
    low_stock = Product.query.filter(Product.quantity_in_stock <= 10).limit(50).all()
    best = (db.session.query(SaleItem.product_name, db.func.sum(SaleItem.quantity_sold).label('qty'))
            .group_by(SaleItem.product_name).order_by(db.func.sum(SaleItem.quantity_sold).desc()).limit(10).all())
    thirty_days_ago = datetime.utcnow() - timedelta(days=30)
    sales_trend = (db.session.query(db.func.date(Sale.sale_datetime).label('day'),
                                    db.func.sum(Sale.total_price).label('revenue'))
                   .filter(Sale.sale_datetime >= thirty_days_ago)
                   .group_by(db.func.date(Sale.sale_datetime))
                   .order_by(db.func.date(Sale.sale_datetime)).all())
    # trend_days = [row[0].isoformat() for row in sales_trend]
    # trend_values = [row[1] for row in sales_trend]

    trend_days = [row[0] for row in sales_trend]  # no isoformat()
    trend_values = [row[1] for row in sales_trend]


    best_labels = [r[0] for r in best]
    best_values = [r[1] for r in best]
    return render_template('dashboard.html', total_revenue=total_revenue, total_profit=total_profit,
                           total_items_sold=total_items_sold, total_bills=total_bills,
                           low_stock=low_stock, best_labels=best_labels, best_values=best_values,
                           trend_days=trend_days, trend_values=trend_values)

# Register/login/logout (same as before)
@app.route('/register', methods=['GET','POST'])
def register():
    if request.method=='POST':
        name = request.form.get('name','').strip()
        email = request.form.get('email','').strip().lower()
        pw = request.form.get('password','')
        role = request.form.get('role') or RoleEnum.CASHIER
        if not name or not email or not pw:
            flash('Fill all fields','danger'); return redirect(url_for('register'))
        if User.query.filter_by(email=email).first():
            flash('Email already registered','danger'); return redirect(url_for('register'))
        u = User(name=name, email=email, role=role); u.set_password(pw); db.session.add(u); db.session.commit()
        sub = Subscription(user_id=u.user_id, plan='free-trial', start_date=datetime.utcnow(), end_date=datetime.utcnow()+timedelta(days=7), status=SubscriptionStatus.ACTIVE)
        db.session.add(sub); db.session.commit()
        login_user(u); flash('Registered. Free 7-day trial activated.','success'); return redirect(url_for('dashboard'))
    return render_template('register.html')

@app.route('/login', methods=['GET','POST'])
def login():
    if request.method=='POST':
        email = request.form.get('email','').strip().lower(); pw = request.form.get('password','')
        user = User.query.filter_by(email=email).first()
        if user and user.check_password(pw):
            login_user(user); flash('Logged in','success'); return redirect(url_for('dashboard'))
        flash('Invalid credentials','danger')
    return render_template('login.html')

@app.route('/logout')
@login_required
def logout():
    logout_user(); flash('Logged out','info'); return redirect(url_for('login'))

# Products CRUD
@app.route('/products')
@login_required
def products():
    page = int(request.args.get('page',1))
    per = min(int(request.args.get('per',100)), 500)  # show up to 500 per page for large catalogs (change as needed)
    q = request.args.get('q','').strip()
    if q:
        pattern = f"%{q}%"
        query = Product.query.filter(Product.name.ilike(pattern)).order_by(Product.name)
    else:
        query = Product.query.order_by(Product.name)
    products = query.limit(per).offset((page-1)*per).all()
    return render_template('products.html', products=products)

@app.route('/products/add', methods=['GET','POST'])
@login_required
def add_product():
    if request.method == 'POST':
        name = request.form.get('name').strip(); price = float(request.form.get('price') or 0.0)
        pp = request.form.get('purchase_price'); purchase_price = float(pp) if pp else None
        qty = int(request.form.get('quantity_in_stock') or 0); category = request.form.get('category')
        p = Product(name=name, price=price, purchase_price=purchase_price, quantity_in_stock=qty, category=category)
        db.session.add(p); db.session.commit(); flash('Product added','success'); return redirect(url_for('products'))
    return render_template('product_form.html', action='Add', product=None)

@app.route('/products/edit/<product_id>', methods=['GET','POST'])
@login_required
def edit_product(product_id):
    p = Product.query.get_or_404(product_id)
    if request.method=='POST':
        p.name = request.form.get('name').strip(); p.price = float(request.form.get('price') or 0.0)
        pp = request.form.get('purchase_price'); p.purchase_price = float(pp) if pp else None
        p.quantity_in_stock = int(request.form.get('quantity_in_stock') or 0); p.category = request.form.get('category')
        db.session.commit(); flash('Product updated','success'); return redirect(url_for('products'))
    return render_template('product_form.html', action='Edit', product=p)

@app.route('/products/delete/<product_id>', methods=['POST'])
@login_required
def delete_product(product_id):
    p = Product.query.get_or_404(product_id); db.session.delete(p); db.session.commit(); flash('Product deleted','info'); return redirect(url_for('products'))

# Product lookup page (quick view)
@app.route('/product_lookup')
@login_required
def product_lookup():
    return render_template('product_lookup.html')

# Sales & billing: new sale uses cart_json (JSON sent from client); protected by subscription
@app.route('/sales')
@login_required
@subscription_required
def sales():
    sales = Sale.query.order_by(Sale.sale_datetime.desc()).limit(200).all()
    return render_template('sales.html', sales=sales)

@app.route('/sales/new', methods=['GET','POST'])
@login_required
@subscription_required
def new_sale():
    if request.method=='POST':
        cart_json = request.form.get('cart_json','')
        if not cart_json:
            flash('Cart empty', 'warning'); return redirect(url_for('new_sale'))
        try:
            items = json.loads(cart_json)
        except Exception as e:
            flash('Invalid cart data', 'danger'); return redirect(url_for('new_sale'))
        # items: [{product_id, qty}, ...]
        if not items:
            flash('Cart empty', 'warning'); return redirect(url_for('new_sale'))
        # Validate and create sale atomically
        sale = Sale(total_price=0.0, total_cost=0.0, cashier_id=current_user.user_id)
        db.session.add(sale)
        total_price = 0.0; total_cost = 0.0
        for it in items:
            pid = it.get('product_id'); qty = int(it.get('qty') or 0)
            if qty <= 0:
                db.session.rollback(); flash('Quantity must be > 0','danger'); return redirect(url_for('new_sale'))
            prod = Product.query.get(pid)
            if not prod:
                db.session.rollback(); flash(f'Product not found: {pid}','danger'); return redirect(url_for('new_sale'))
            if prod.quantity_in_stock < qty:
                db.session.rollback(); flash(f'Insufficient stock for {prod.name} (have {prod.quantity_in_stock})','danger'); return redirect(url_for('new_sale'))
            line_total = prod.price * qty; line_cost = (prod.purchase_price or 0.0) * qty
            si = SaleItem(sale_id=sale.sale_id, product_id=prod.product_id, product_name=prod.name,
                          quantity_sold=qty, unit_price=prod.price, unit_cost=prod.purchase_price, line_total=line_total)
            db.session.add(si)
            prod.quantity_in_stock -= qty
            total_price += line_total; total_cost += line_cost
        sale.total_price = total_price; sale.total_cost = total_cost
        db.session.commit()
        flash(f'Sale created: {sale.sale_id} (Total: ₹{total_price:.2f})','success')
        return redirect(url_for('sales'))
    # GET
    return render_template('sale_form.html')

@app.route('/invoice/<sale_id>')
@login_required
@subscription_required
def invoice(sale_id):
    sale = Sale.query.get_or_404(sale_id)
    items = SaleItem.query.filter_by(sale_id=sale_id).all()
    return render_template('invoice.html', sale=sale, items=items)

# PDF generation for a small receipt-style bill
@app.route('/invoice/<sale_id>/pdf')
@login_required
@subscription_required
def invoice_pdf(sale_id):
    sale = Sale.query.get_or_404(sale_id)
    items = SaleItem.query.filter_by(sale_id=sale_id).all()
    # build small PDF (A6 landscape) receipt
    buf = BytesIO()
    width, height = landscape(A6)
    c = canvas.Canvas(buf, pagesize=(width, height))
    c.setFont("Helvetica-Bold", 10)
    margin = 6 * mm
    x = margin; y = height - margin
    c.drawString(x, y, "ShopManager - Receipt")
    c.setFont("Helvetica", 7)
    y -= 8
    c.drawString(x, y, f"Sale ID: {sale.sale_id}")
    y -= 8
    c.drawString(x, y, f"Date: {sale.sale_datetime.strftime('%Y-%m-%d %H:%M')}")
    y -= 10
    c.line(x, y, width - margin, y); y -= 8
    c.setFont("Helvetica-Bold", 8); c.drawString(x, y, "Item"); c.drawString(x+70, y,"QTY"); c.drawString(x+100, y, "Price"); c.drawString(x+135, y, "Total")
    y -= 8; c.setFont("Helvetica", 8)
    for it in items:
        name = (it.product_name[:18] + '...') if len(it.product_name) > 18 else it.product_name
        c.drawString(x, y, name)
        c.drawRightString(x+95, y, str(it.quantity_sold))
        c.drawRightString(x+130, y, f"₹{it.unit_price:.2f}")
        c.drawRightString(width - margin, y, f"₹{it.line_total:.2f}")
        y -= 9
        if y < margin + 20:
            c.showPage(); y = height - margin
    y -= 4; c.line(x, y, width - margin, y); y -= 8
    c.setFont("Helvetica-Bold", 9); c.drawRightString(width - margin, y, f"Total: ₹{sale.total_price:.2f}")
    c.showPage(); c.save(); buf.seek(0)
    return send_file(buf, as_attachment=True, download_name=f"receipt_{sale.sale_id}.pdf", mimetype='application/pdf')

# Export CSV
@app.route('/export/products')
@login_required
def export_products():
    products = Product.query.all()
    df = pd.DataFrame([{ 'product_id':p.product_id, 'name':p.name, 'price':p.price, 'purchase_price':p.purchase_price, 'quantity_in_stock':p.quantity_in_stock, 'category':p.category } for p in products])
    buf = BytesIO(); df.to_csv(buf, index=False); buf.seek(0)
    return send_file(buf, as_attachment=True, download_name='products.csv', mimetype='text/csv')

@app.route('/export/sales')
@login_required
@subscription_required
def export_sales():
    rows=[]; sales=Sale.query.all()
    for s in sales:
        for it in s.items:
            rows.append({'sale_id':s.sale_id,'date':s.sale_datetime.isoformat(),'product':it.product_name,'qty':it.quantity_sold,'line_total':it.line_total})
    df=pd.DataFrame(rows); buf=BytesIO(); df.to_csv(buf,index=False); buf.seek(0)
    return send_file(buf, as_attachment=True, download_name='sales.csv', mimetype='text/csv')

# Subscription page + admin extend
@app.route('/subscription')
@login_required
def subscription():
    sub = current_user.subscription
    return render_template('subscription.html', subscription=sub)

@app.route('/admin/extend_subscription/<user_id>', methods=['POST'])
@login_required
def admin_extend_subscription(user_id):
    if current_user.role != RoleEnum.ADMIN:
        flash('Only admin can extend subscriptions','danger'); return redirect(url_for('dashboard'))
    user = User.query.get_or_404(user_id); sub = user.subscription
    if not sub:
        sub = Subscription(user_id=user.user_id, plan='manual', start_date=datetime.utcnow(), end_date=datetime.utcnow()+timedelta(days=30), status=SubscriptionStatus.ACTIVE); db.session.add(sub)
    else:
        sub.end_date = sub.end_date + timedelta(days=30); sub.status = SubscriptionStatus.ACTIVE
    db.session.commit(); flash('Subscription extended by 30 days','success'); return redirect(url_for('dashboard'))

# ---------- Create default admin on first run ----------
if __name__ == '__main__':
    ensure_files()
    with app.app_context():
        if User.query.filter_by(email='admin@local').first() is None:
            admin = User(name='Admin', email='admin@local', role=RoleEnum.ADMIN)
            admin.set_password('adminpass')
            db.session.add(admin); db.session.commit()
            sub = Subscription(user_id=admin.user_id, plan='admin', start_date=datetime.utcnow(), end_date=datetime.utcnow()+timedelta(days=3650), status=SubscriptionStatus.ACTIVE)
            db.session.add(sub); db.session.commit()
            print("Created default admin: admin@local / adminpass")
    app.run(debug=True, host='0.0.0.0', port=5000)
