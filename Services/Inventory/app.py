from flask import Flask, render_template, request, jsonify, redirect, url_for, flash, session
from models import (Base, engine, SessionLocal, Products, Categories, BrandNames, Suppliers, 
                    UnitofMeasure, HazardClass, StorageConditions, StorageLocation, StaffInitials, 
                    InventoryRecords, Issuing, Transactions, TrainingUse, DisposedItems, User, Reports, EmailConfiguration, get_db_session, close_db_session)
from datetime import datetime, timedelta, UTC
from functools import wraps
from sqlalchemy.orm import joinedload
from sqlalchemy import func, text
import os
from dotenv import load_dotenv
from report_routes import report_bp, generate_report_post
# from report_generator import (
#     generate_report_endpoint,
#     download_report_endpoint,
#     mark_report_downloaded_endpoint,
#     check_new_reports_endpoint
# )
from functools import wraps
from email_service import EmailService, get_email_service
import logging
# from flask_wtf.csrf import CSRFProtect


logger = logging.getLogger(__name__)

load_dotenv()

SERVICE_NAME = 'Inventory Management'
SERVICE_PORT = 5001
MASTER_URL = os.getenv('MASTER_URL', 'http://localhost:5000')

os.makedirs('logs', exist_ok=True)
logging.basicConfig(
    filename='logs/inventory_service.log',
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
# csrf = CSRFProtect()

app = Flask(__name__)
app.config['SECRET_KEY'] = os.getenv('SECRET_KEY')
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(hours=24)
app.register_blueprint(report_bp)
# csrf.init_app(app)


# Initialize database
Base.metadata.create_all(bind=engine)

def get_db():
    """Get database session"""
    return SessionLocal()


# ============== Authentication Decorators ==================

def login_required(f):
    """Decorator to require login"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            flash('Please log in to access this page.', 'warning')
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function

def admin_required(f):
    """Decorator to require admin role"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            flash('Please log in to access this page.', 'warning')
            return redirect(url_for('login'))
        if session.get('role') != 'admin':
            flash('Access denied. Admin privileges required.', 'danger')
            return redirect(url_for('index'))
        return f(*args, **kwargs)
    return decorated_function


def admin_or_superuser_required(f):
    """Decorator to require admin or superuser role"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            flash('Please log in to access this page.', 'warning')
            return redirect(url_for('login'))
        if session.get('role') not in ['admin', 'superuser']:
            flash('Access denied. Admin or Superuser privileges required.', 'danger')
            return redirect(url_for('index'))
        return f(*args, **kwargs)
    return decorated_function


# ==================== Authentication Routes ====================
@app.route('/health')
def health_check():
    return jsonify({'status':'healthy'}), 200

@app.route('/login', methods=['GET', 'POST'])
def login():
    """Login page"""
    if request.method == 'POST':
        db = get_db()
        username = request.form.get('username')
        password = request.form.get('password')
        role = request.form.get('role')  
        
        user = db.query(User).filter_by(Username=username, Role=role, IsActive=True).first()
        
        if user and user.check_password(password):
            # Update last login
            user.LastLogin = datetime.utcnow()
            db.commit()
            
            # Set session
            session.permanent = True
            session['user_id'] = user.UserID
            session['username'] = user.Username
            session['role'] = user.Role
            session['staff_id'] = user.StaffID
            
            # Get full name based on role
            if user.Role in ['staff', 'superuser'] and user.staff:
                session['full_name'] = user.staff.FullName
            else:
                session['full_name'] = 'Administrator'
            
            flash(f'Welcome back, {session["full_name"]}!', 'success')
            db.close()
            return redirect(url_for('index'))
        else:
            flash('Invalid username, password, or role selection.', 'danger')
            db.close()
    
    return render_template('login.html')


@app.route('/logout')
@login_required
def logout():
    """Logout user"""
    username = session.get('full_name', 'User')
    session.clear()
    flash(f'Goodbye, {username}! You have been logged out.', 'info')
    return redirect(url_for('login'))


@app.route('/admin/manage-users')
@admin_required
def manage_users():
    """Admin page to manage user accounts"""
    db = get_db()
    users = db.query(User).options(joinedload(User.staff)).all()
    staff_without_accounts = db.query(StaffInitials).filter(
        ~StaffInitials.StaffID.in_(
            db.query(User.StaffID).filter(User.StaffID.isnot(None))
        )
    ).all()
    db.close()
    return render_template('manage_users.html', users=users, staff_without_accounts=staff_without_accounts)


@app.route('/admin/create-user', methods=['POST'])
@admin_required
def create_user():
    """Admin creates a new user account"""
    db = get_db()
    try:
        role = request.form.get('role')
        password = request.form.get('password')
        
        if role == 'admin':
            username = request.form.get('username')
            staff_id = None
        elif role == 'superuser':
            staff_id = request.form.get('staff_id')
            staff = db.query(StaffInitials).filter_by(StaffID=staff_id).first()
            if not staff:
                flash('Staff member not found!', 'danger')
                db.close()
                return redirect(url_for('manage_users'))
            username = staff.StaffInitials
        else:  # staff
            staff_id = request.form.get('staff_id')
            staff = db.query(StaffInitials).filter_by(StaffID=staff_id).first()
            if not staff:
                flash('Staff member not found!', 'danger')
                db.close()
                return redirect(url_for('manage_users'))
            username = staff.StaffInitials
        
        # Check if username already exists
        existing_user = db.query(User).filter_by(Username=username).first()
        if existing_user:
            flash(f'User account with username "{username}" already exists!', 'danger')
            db.close()
            return redirect(url_for('manage_users'))
        
        # Create new user
        new_user = User(
            Username=username,
            Role=role,
            StaffID=staff_id,
            CreatedBy=session.get('user_id')
        )
        new_user.set_password(password)
        
        db.add(new_user)
        db.commit()
        
        flash(f'User account for "{username}" created successfully!', 'success')
        db.close()
        return redirect(url_for('manage_users'))
        
    except Exception as e:
        db.rollback()
        flash(f'Error creating user: {str(e)}', 'danger')
        db.close()
        return redirect(url_for('manage_users'))


@app.route('/admin/toggle-user/<int:user_id>')
@admin_required
def toggle_user_status(user_id):
    """Admin toggles user active status"""
    db = get_db()
    try:
        user = db.query(User).filter_by(UserID=user_id).first()
        if user:
            user.IsActive = not user.IsActive
            db.commit()
            status = "activated" if user.IsActive else "deactivated"
            flash(f'User "{user.Username}" has been {status}.', 'success')
        else:
            flash('User not found!', 'danger')
    except Exception as e:
        db.rollback()
        flash(f'Error updating user status: {str(e)}', 'danger')
    finally:
        db.close()
    
    return redirect(url_for('manage_users'))


@app.route('/admin/reset-password/<int:user_id>', methods=['POST'])
@admin_required
def reset_password(user_id):
    """Admin resets user password"""
    db = get_db()
    try:
        new_password = request.form.get('new_password')
        user = db.query(User).filter_by(UserID=user_id).first()
        
        if user:
            user.set_password(new_password)
            db.commit()
            flash(f'Password for "{user.Username}" has been reset successfully!', 'success')
        else:
            flash('User not found!', 'danger')
    except Exception as e:
        db.rollback()
        flash(f'Error resetting password: {str(e)}', 'danger')
    finally:
        db.close()
    
    return redirect(url_for('manage_users'))


@app.route('/change-password', methods=['GET', 'POST'])
@login_required
def change_password():
    """User changes their own password"""
    if request.method == 'POST':
        db = get_db()
        try:
            current_password = request.form.get('current_password')
            new_password = request.form.get('new_password')
            confirm_password = request.form.get('confirm_password')
            
            user = db.query(User).filter_by(UserID=session.get('user_id')).first()
            
            if not user.check_password(current_password):
                flash('Current password is incorrect!', 'danger')
            elif new_password != confirm_password:
                flash('New passwords do not match!', 'danger')
            else:
                user.set_password(new_password)
                db.commit()
                flash('Password changed successfully!', 'success')
                db.close()
                return redirect(url_for('index'))
        except Exception as e:
            db.rollback()
            flash(f'Error changing password: {str(e)}', 'danger')
        finally:
            db.close()
    
    return render_template('change_password.html')

@app.route('/admin/edit-user/<int:user_id>', methods=['POST'])
@admin_required
def edit_user(user_id):
    """Admin edits user role and status"""
    db = get_db()
    try:
        user = db.query(User).filter_by(UserID=user_id).first()
        
        if not user:
            flash('User not found!', 'danger')
            db.close()
            return redirect(url_for('manage_users'))
        
        # Get form data
        new_role = request.form.get('role')
        is_active = request.form.get('is_active') == '1'
        
        # Prevent admin from deactivating themselves
        if user_id == session.get('user_id') and not is_active:
            flash('You cannot deactivate your own account!', 'warning')
            db.close()
            return redirect(url_for('manage_users'))
        
        # Prevent admin from demoting themselves
        if user_id == session.get('user_id') and user.Role == 'admin' and new_role != 'admin':
            flash('You cannot change your own role!', 'warning')
            db.close()
            return redirect(url_for('manage_users'))
        
        # Update user
        old_role = user.Role
        old_status = "Active" if user.IsActive else "Inactive"
        
        user.Role = new_role
        user.IsActive = is_active
        
        db.commit()
        
        # Build success message
        changes = []
        if old_role != new_role:
            changes.append(f"role changed from {old_role} to {new_role}")
        
        new_status = "Active" if is_active else "Inactive"
        if old_status != new_status:
            changes.append(f"status changed to {new_status}")
        
        if changes:
            flash(f'User "{user.Username}" updated: {", ".join(changes)}.', 'success')
        else:
            flash(f'No changes made to user "{user.Username}".', 'info')
        
    except Exception as e:
        db.rollback()
        flash(f'Error updating user: {str(e)}', 'danger')
    finally:
        db.close()
    
    return redirect(url_for('manage_users'))

@app.route('/admin/update-tables')
@admin_or_superuser_required
def update_tables():
    """Admin/Superuser page to update reference tables"""
    db = get_db()
    
    categories = db.query(Categories).options(joinedload(Categories.products)).all()
    brands = db.query(BrandNames).options(joinedload(BrandNames.products)).all()
    suppliers = db.query(Suppliers).options(joinedload(Suppliers.products)).all()
    units = db.query(UnitofMeasure).options(joinedload(UnitofMeasure.products)).all()
    hazard_classes = db.query(HazardClass).options(joinedload(HazardClass.products)).all()
    storage_conditions = db.query(StorageConditions).options(joinedload(StorageConditions.products)).all()
    storage_locations = db.query(StorageLocation).options(joinedload(StorageLocation.products)).all()
    
    staff_list = db.query(StaffInitials).all()
    
    for staff in staff_list:
        staff.user = db.query(User).filter_by(StaffID=staff.StaffID).first()
        staff.products = db.query(Products).filter_by(StaffID=staff.StaffID).all()
    
    all_products = db.query(Products).options(
        joinedload(Products.category),
        joinedload(Products.brand),
        joinedload(Products.unit)
    ).filter(Products.IsArchived == False).order_by(Products.ProductName).all()
    
    grouped_products = {}
    for product in all_products:
        if product.ProductName not in grouped_products:
            grouped_products[product.ProductName] = []
        grouped_products[product.ProductName].append(product)
    
    db.close()
    
    return render_template('update_tables.html',
                         categories=categories,
                         brands=brands,
                         suppliers=suppliers,
                         units=units,
                         hazard_classes=hazard_classes,
                         storage_conditions=storage_conditions,
                         storage_locations=storage_locations,
                         staff_list=staff_list,
                         all_products=all_products,
                         grouped_products=grouped_products)


@app.route('/admin/add-staff', methods=['POST'])
@admin_or_superuser_required
def add_staff():
    """Add new staff member (Admin/Superuser)"""
    db = get_db()
    try:
        staff_initials = request.form.get('staff_initials').strip().upper()
        full_name = request.form.get('full_name').strip()
        
        # Check if staff initials already exist
        existing = db.query(StaffInitials).filter_by(StaffInitials=staff_initials).first()
        if existing:
            flash(f'Staff member with initials "{staff_initials}" already exists!', 'warning')
        else:
            new_staff = StaffInitials(
                StaffInitials=staff_initials,
                FullName=full_name
            )
            db.add(new_staff)
            db.commit()
            flash(f'Staff member "{full_name}" ({staff_initials}) added successfully!', 'success')
    except Exception as e:
        db.rollback()
        flash(f'Error adding staff member: {str(e)}', 'danger')
    finally:
        db.close()
    
    return redirect(url_for('update_tables'))


@app.route('/admin/delete-staff/<int:staff_id>')
@admin_or_superuser_required
def delete_staff(staff_id):
    """Delete staff member (Admin/Superuser)"""
    db = get_db()
    try:
        staff = db.query(StaffInitials).filter_by(StaffID=staff_id).first()
        if staff:
            # Check if staff has associated user account
            user = db.query(User).filter_by(StaffID=staff_id).first()
            if user:
                flash(f'Cannot delete staff member "{staff.FullName}" - they have a user account! Delete or reassign the user account first.', 'danger')
                db.close()
                return redirect(url_for('update_tables'))
            
            # Check if staff has associated products
            products_count = db.query(Products).filter_by(StaffID=staff_id).count()
            if products_count > 0:
                flash(f'Cannot delete staff member "{staff.FullName}" - they have {products_count} associated product(s)!', 'danger')
            else:
                # Check if staff has associated transactions
                transactions_count = db.query(Transactions).filter_by(StaffID=staff_id).count()
                if transactions_count > 0:
                    flash(f'Cannot delete staff member "{staff.FullName}" - they have {transactions_count} associated transaction(s)!', 'danger')
                else:
                    staff_name = staff.FullName
                    db.delete(staff)
                    db.commit()
                    flash(f'Staff member "{staff_name}" deleted successfully!', 'success')
    except Exception as e:
        db.rollback()
        flash(f'Error deleting staff member: {str(e)}', 'danger')
    finally:
        db.close()
    
    return redirect(url_for('update_tables'))

@app.route('/admin/add-category', methods=['POST'])
@admin_or_superuser_required
def add_category():
    """Add new category"""
    db = get_db()
    try:
        category_name = request.form.get('category_name')
        description = request.form.get('description')
        
        existing = db.query(Categories).filter_by(CategoryName=category_name).first()
        if existing:
            flash(f'Category "{category_name}" already exists!', 'warning')
        else:
            new_category = Categories(CategoryName=category_name, Description=description)
            db.add(new_category)
            db.commit()
            flash(f'Category "{category_name}" added successfully!', 'success')
    except Exception as e:
        db.rollback()
        flash(f'Error adding category: {str(e)}', 'danger')
    finally:
        db.close()
    
    return redirect(url_for('update_tables'))


@app.route('/admin/delete-category/<int:category_id>')
@admin_or_superuser_required
def delete_category(category_id):
    """Delete category"""
    db = get_db()
    try:
        category = db.query(Categories).filter_by(CategoryID=category_id).first()
        if category:
            # Check if category is in use
            products_count = db.query(Products).filter_by(CategoryID=category_id).count()
            if products_count > 0:
                flash(f'Cannot delete category "{category.CategoryName}" - it is used by {products_count} product(s)!', 'danger')
            else:
                db.delete(category)
                db.commit()
                flash(f'Category "{category.CategoryName}" deleted successfully!', 'success')
    except Exception as e:
        db.rollback()
        flash(f'Error deleting category: {str(e)}', 'danger')
    finally:
        db.close()
    
    return redirect(url_for('update_tables'))


@app.route('/admin/add-brand', methods=['POST'])
@admin_or_superuser_required
def add_brand():
    """Add new brand"""
    db = get_db()
    try:
        brand_name = request.form.get('brand_name')
        
        existing = db.query(BrandNames).filter_by(BrandNames=brand_name).first()
        if existing:
            flash(f'Brand "{brand_name}" already exists!', 'warning')
        else:
            # Resync sequence to prevent duplicate key errors after manual inserts/restores
            db.execute(text("""
                SELECT setval(
                    pg_get_serial_sequence('"BrandNames"', 'BrandNameID'),
                    COALESCE((SELECT MAX("BrandNameID") FROM "BrandNames"), 0) + 1,
                    false
                )
            """))

            new_brand = BrandNames(BrandNames=brand_name)
            db.add(new_brand)
            db.commit()
            flash(f'Brand "{brand_name}" added successfully!', 'success')

    except Exception as e:
        db.rollback()
        flash(f'Error adding brand: {str(e)}', 'danger')
    finally:
        db.close()
    
    return redirect(url_for('update_tables'))


@app.route('/admin/delete-brand/<int:brand_id>')
@admin_or_superuser_required
def delete_brand(brand_id):
    """Delete brand"""
    db = get_db()
    try:
        brand = db.query(BrandNames).filter_by(BrandNameID=brand_id).first()
        if brand:
            products_count = db.query(Products).filter_by(BrandNameID=brand_id).count()
            if products_count > 0:
                flash(f'Cannot delete brand "{brand.BrandNames}" - it is used by {products_count} product(s)!', 'danger')
            else:
                db.delete(brand)
                db.commit()
                flash(f'Brand "{brand.BrandNames}" deleted successfully!', 'success')
    except Exception as e:
        db.rollback()
        flash(f'Error deleting brand: {str(e)}', 'danger')
    finally:
        db.close()
    
    return redirect(url_for('update_tables'))


@app.route('/admin/add-supplier', methods=['POST'])
@admin_or_superuser_required
def add_supplier():
    """Add new supplier"""
    db = get_db()
    try:
        supplier_name = request.form.get('supplier_name')
        contact_person = request.form.get('contact_person')
        phone = request.form.get('phone')
        email = request.form.get('email')
        address = request.form.get('address')
        accreditation_status = request.form.get('accreditation_status') == 'on'
        accreditation_type = request.form.get('accreditation_type')
        validity_of_accreditation = request.form.get('validity_of_accreditation')
        licence_certificate = request.form.get('licence_certificate') == 'on'
        location = request.form.get('location')
        remarks_notes = request.form.get('remarks_notes')
        
        existing = db.query(Suppliers).filter_by(SupplierName=supplier_name).first()
        if existing:
            flash(f'Supplier "{supplier_name}" already exists!', 'warning')
        else:
            new_supplier = Suppliers(
                SupplierName=supplier_name,
                ContactPerson=contact_person,
                Phone=phone,
                Email=email,
                Address=address,
                AccreditationStatus=accreditation_status,
                AccreditationType=accreditation_type,
                ValidityOfAccreditation=validity_of_accreditation,
                LicienceCertificate=licence_certificate,
                Location=location,
                RemarksNotes=remarks_notes
            )
            db.add(new_supplier)
            db.commit()
            flash(f'Supplier "{supplier_name}" added successfully!', 'success')
    except Exception as e:
        db.rollback()
        flash(f'Error adding supplier: {str(e)}', 'danger')
    finally:
        db.close()
    
    return redirect(url_for('update_tables'))


@app.route('/admin/delete-supplier/<int:supplier_id>')
@admin_or_superuser_required
def delete_supplier(supplier_id):
    """Delete supplier"""
    db = get_db()
    try:
        supplier = db.query(Suppliers).filter_by(SupplierID=supplier_id).first()
        if supplier:
            products_count = db.query(Products).filter_by(SupplierID=supplier_id).count()
            if products_count > 0:
                flash(f'Cannot delete supplier "{supplier.SupplierName}" - it is used by {products_count} product(s)!', 'danger')
            else:
                db.delete(supplier)
                db.commit()
                flash(f'Supplier "{supplier.SupplierName}" deleted successfully!', 'success')
    except Exception as e:
        db.rollback()
        flash(f'Error deleting supplier: {str(e)}', 'danger')
    finally:
        db.close()
    
    return redirect(url_for('update_tables'))


@app.route('/admin/edit-supplier/<int:supplier_id>', methods=['POST'])
@admin_or_superuser_required
def edit_supplier(supplier_id):
    """Edit supplier details"""
    db = get_db()
    try:
        supplier = db.query(Suppliers).filter_by(SupplierID=supplier_id).first()
        
        if not supplier:
            flash('Supplier not found!', 'danger')
            db.close()
            return redirect(url_for('update_tables'))
        
        # Update all supplier fields
        supplier.SupplierName = request.form.get('supplier_name', supplier.SupplierName)
        supplier.ContactPerson = request.form.get('contact_person')
        supplier.Phone = request.form.get('phone')
        supplier.Email = request.form.get('email')
        supplier.Address = request.form.get('address')
        supplier.AccreditationStatus = request.form.get('accreditation_status') == 'on'
        supplier.AccreditationType = request.form.get('accreditation_type')
        supplier.ValidityOfAccreditation = request.form.get('validity_of_accreditation')
        supplier.LicienceCertificate = request.form.get('licence_certificate') == 'on'
        supplier.Location = request.form.get('location')
        supplier.RemarksNotes = request.form.get('remarks_notes')
        
        db.commit()
        flash(f'Supplier "{supplier.SupplierName}" updated successfully!', 'success')
        
    except Exception as e:
        db.rollback()
        flash(f'Error updating supplier: {str(e)}', 'danger')
    finally:
        db.close()
    
    return redirect(url_for('update_tables'))


@app.route('/admin/add-unit', methods=['POST'])
@admin_or_superuser_required
def add_unit():
    """Add new unit of measure"""
    db = get_db()
    try:
        unit_name = request.form.get('unit_name')
        
        existing = db.query(UnitofMeasure).filter_by(Units=unit_name).first()
        if existing:
            flash(f'Unit "{unit_name}" already exists!', 'warning')
        else:
            new_unit = UnitofMeasure(Units=unit_name)
            db.add(new_unit)
            db.commit()
            flash(f'Unit "{unit_name}" added successfully!', 'success')
    except Exception as e:
        db.rollback()
        flash(f'Error adding unit: {str(e)}', 'danger')
    finally:
        db.close()
    
    return redirect(url_for('update_tables'))


@app.route('/admin/delete-unit/<int:unit_id>')
@admin_or_superuser_required
def delete_unit(unit_id):
    """Delete unit"""
    db = get_db()
    try:
        unit = db.query(UnitofMeasure).filter_by(UnitID=unit_id).first()
        if unit:
            products_count = db.query(Products).filter_by(UnitID=unit_id).count()
            if products_count > 0:
                flash(f'Cannot delete unit "{unit.Units}" - it is used by {products_count} product(s)!', 'danger')
            else:
                db.delete(unit)
                db.commit()
                flash(f'Unit "{unit.Units}" deleted successfully!', 'success')
    except Exception as e:
        db.rollback()
        flash(f'Error deleting unit: {str(e)}', 'danger')
    finally:
        db.close()
    
    return redirect(url_for('update_tables'))


@app.route('/admin/add-hazard-class', methods=['POST'])
@admin_or_superuser_required
def add_hazard_class():
    """Add new hazard class"""
    db = get_db()
    try:
        hazard_name = request.form.get('hazard_name')
        
        existing = db.query(HazardClass).filter_by(HazardClass=hazard_name).first()
        if existing:
            flash(f'Hazard class "{hazard_name}" already exists!', 'warning')
        else:
            new_hazard = HazardClass(HazardClass=hazard_name)
            db.add(new_hazard)
            db.commit()
            flash(f'Hazard class "{hazard_name}" added successfully!', 'success')
    except Exception as e:
        db.rollback()
        flash(f'Error adding hazard class: {str(e)}', 'danger')
    finally:
        db.close()
    
    return redirect(url_for('update_tables'))


@app.route('/admin/delete-hazard-class/<int:hazard_id>')
@admin_or_superuser_required
def delete_hazard_class(hazard_id):
    """Delete hazard class"""
    db = get_db()
    try:
        hazard = db.query(HazardClass).filter_by(HazardClassID=hazard_id).first()
        if hazard:
            products_count = db.query(Products).filter_by(HazardClassID=hazard_id).count()
            if products_count > 0:
                flash(f'Cannot delete hazard class "{hazard.HazardClass}" - it is used by {products_count} product(s)!', 'danger')
            else:
                db.delete(hazard)
                db.commit()
                flash(f'Hazard class "{hazard.HazardClass}" deleted successfully!', 'success')
    except Exception as e:
        db.rollback()
        flash(f'Error deleting hazard class: {str(e)}', 'danger')
    finally:
        db.close()
    
    return redirect(url_for('update_tables'))


@app.route('/admin/add-storage-condition', methods=['POST'])
@admin_or_superuser_required
def add_storage_condition():
    """Add new storage condition"""
    db = get_db()
    try:
        condition_name = request.form.get('condition_name')
        
        existing = db.query(StorageConditions).filter_by(StorageConditions=condition_name).first()
        if existing:
            flash(f'Storage condition "{condition_name}" already exists!', 'warning')
        else:
            new_condition = StorageConditions(StorageConditions=condition_name)
            db.add(new_condition)
            db.commit()
            flash(f'Storage condition "{condition_name}" added successfully!', 'success')
    except Exception as e:
        db.rollback()
        flash(f'Error adding storage condition: {str(e)}', 'danger')
    finally:
        db.close()
    
    return redirect(url_for('update_tables'))


@app.route('/admin/delete-storage-condition/<int:condition_id>')
@admin_or_superuser_required
def delete_storage_condition(condition_id):
    """Delete storage condition"""
    db = get_db()
    try:
        condition = db.query(StorageConditions).filter_by(StorageConditionID=condition_id).first()
        if condition:
            products_count = db.query(Products).filter_by(StorageConditionID=condition_id).count()
            if products_count > 0:
                flash(f'Cannot delete storage condition "{condition.StorageConditions}" - it is used by {products_count} product(s)!', 'danger')
            else:
                db.delete(condition)
                db.commit()
                flash(f'Storage condition "{condition.StorageConditions}" deleted successfully!', 'success')
    except Exception as e:
        db.rollback()
        flash(f'Error deleting storage condition: {str(e)}', 'danger')
    finally:
        db.close()
    
    return redirect(url_for('update_tables'))


@app.route('/admin/add-storage-location', methods=['POST'])
@admin_or_superuser_required
def add_storage_location():
    """Add new storage location"""
    db = get_db()
    try:
        location_name = request.form.get('location_name')
        
        existing = db.query(StorageLocation).filter_by(StorageLocation=location_name).first()
        if existing:
            flash(f'Storage location "{location_name}" already exists!', 'warning')
        else:
            new_location = StorageLocation(StorageLocation=location_name)
            db.add(new_location)
            db.commit()
            flash(f'Storage location "{location_name}" added successfully!', 'success')
    except Exception as e:
        db.rollback()
        flash(f'Error adding storage location: {str(e)}', 'danger')
    finally:
        db.close()
    
    return redirect(url_for('update_tables'))


@app.route('/admin/delete-storage-location/<int:location_id>')
@admin_or_superuser_required
def delete_storage_location(location_id):
    """Delete storage location"""
    db = get_db()
    try:
        location = db.query(StorageLocation).filter_by(StorageLocationID=location_id).first()
        if location:
            products_count = db.query(Products).filter_by(StorageLocationID=location_id).count()
            if products_count > 0:
                flash(f'Cannot delete storage location "{location.StorageLocation}" - it is used by {products_count} product(s)!', 'danger')
            else:
                db.delete(location)
                db.commit()
                flash(f'Storage location "{location.StorageLocation}" deleted successfully!', 'success')
    except Exception as e:
        db.rollback()
        flash(f'Error deleting storage location: {str(e)}', 'danger')
    finally:
        db.close()
    
    return redirect(url_for('update_tables'))


@app.route('/admin/update-category/<int:category_id>', methods=['POST'])
@admin_or_superuser_required
def update_category(category_id):
    """Update category details"""
    db = get_db()
    try:
        category = db.query(Categories).filter_by(CategoryID=category_id).first()
        
        if not category:
            flash('Category not found!', 'danger')
            db.close()
            return redirect(url_for('update_tables'))
        
        # Update category fields
        category.CategoryName = request.form.get('category_name', category.CategoryName)
        category.Description = request.form.get('description')
        
        db.commit()
        flash(f'Category "{category.CategoryName}" updated successfully!', 'success')
        
    except Exception as e:
        db.rollback()
        flash(f'Error updating category: {str(e)}', 'danger')
    finally:
        db.close()
    
    return redirect(url_for('update_tables'))


@app.route('/admin/update-brand/<int:brand_id>', methods=['POST'])
@admin_or_superuser_required
def update_brand(brand_id):
    """Update brand details"""
    db = get_db()
    try:
        brand = db.query(BrandNames).filter_by(BrandNameID=brand_id).first()
        
        if not brand:
            flash('Brand not found!', 'danger')
            db.close()
            return redirect(url_for('update_tables'))
        
        # Update brand fields
        brand.BrandNames = request.form.get('brand_name', brand.BrandNames)
        
        db.commit()
        flash(f'Brand "{brand.BrandNames}" updated successfully!', 'success')
        
    except Exception as e:
        db.rollback()
        flash(f'Error updating brand: {str(e)}', 'danger')
    finally:
        db.close()
    
    return redirect(url_for('update_tables'))


@app.route('/admin/update-unit/<int:unit_id>', methods=['POST'])
@admin_or_superuser_required
def update_unit(unit_id):
    """Update unit details"""
    db = get_db()
    try:
        unit = db.query(UnitofMeasure).filter_by(UnitID=unit_id).first()
        
        if not unit:
            flash('Unit not found!', 'danger')
            db.close()
            return redirect(url_for('update_tables'))
        
        # Update unit fields
        unit.Units = request.form.get('unit_name', unit.Units)
        
        db.commit()
        flash(f'Unit "{unit.Units}" updated successfully!', 'success')
        
    except Exception as e:
        db.rollback()
        flash(f'Error updating unit: {str(e)}', 'danger')
    finally:
        db.close()
    
    return redirect(url_for('update_tables'))


@app.route('/admin/update-hazard-class/<int:hazard_id>', methods=['POST'])
@admin_or_superuser_required
def update_hazard_class(hazard_id):
    """Update hazard class details"""
    db = get_db()
    try:
        hazard = db.query(HazardClass).filter_by(HazardClassID=hazard_id).first()
        
        if not hazard:
            flash('Hazard class not found!', 'danger')
            db.close()
            return redirect(url_for('update_tables'))
        
        # Update hazard class fields
        hazard.HazardClass = request.form.get('hazard_name', hazard.HazardClass)
        
        db.commit()
        flash(f'Hazard class "{hazard.HazardClass}" updated successfully!', 'success')
        
    except Exception as e:
        db.rollback()
        flash(f'Error updating hazard class: {str(e)}', 'danger')
    finally:
        db.close()
    
    return redirect(url_for('update_tables'))


@app.route('/admin/update-storage-condition/<int:condition_id>', methods=['POST'])
@admin_or_superuser_required
def update_storage_condition(condition_id):
    """Update storage condition details"""
    db = get_db()
    try:
        condition = db.query(StorageConditions).filter_by(StorageConditionID=condition_id).first()
        
        if not condition:
            flash('Storage condition not found!', 'danger')
            db.close()
            return redirect(url_for('update_tables'))
        
        # Update storage condition fields
        condition.StorageConditions = request.form.get('condition_name', condition.StorageConditions)
        
        db.commit()
        flash(f'Storage condition "{condition.StorageConditions}" updated successfully!', 'success')
        
    except Exception as e:
        db.rollback()
        flash(f'Error updating storage condition: {str(e)}', 'danger')
    finally:
        db.close()
    
    return redirect(url_for('update_tables'))


@app.route('/admin/update-storage-location/<int:location_id>', methods=['POST'])
@admin_or_superuser_required
def update_storage_location(location_id):
    """Update storage location details"""
    db = get_db()
    try:
        location = db.query(StorageLocation).filter_by(StorageLocationID=location_id).first()
        
        if not location:
            flash('Storage location not found!', 'danger')
            db.close()
            return redirect(url_for('update_tables'))
        
        # Update storage location fields
        location.StorageLocation = request.form.get('location_name', location.StorageLocation)
        
        db.commit()
        flash(f'Storage location "{location.StorageLocation}" updated successfully!', 'success')
        
    except Exception as e:
        db.rollback()
        flash(f'Error updating storage location: {str(e)}', 'danger')
    finally:
        db.close()
    
    return redirect(url_for('update_tables'))

@app.route('/admin/set-minimum-quantities', methods=['POST'])
@admin_or_superuser_required
def set_minimum_quantities():
    db = get_db()
    try:
        updated_products = {}  
        updated_count = 0
        
        for key, value in request.form.items():
            if key.startswith('min_qty_'):

                product_id = int(key.replace('min_qty_', ''))
                
                product = db.query(Products).filter_by(ProductID=product_id).first()
                
                if not product:
                    continue
                
                try:
                    if value.strip():  
                        min_qty = float(value)
                    else:  
                        min_qty = None
                except ValueError:
                    flash(f'Invalid quantity value for {product.ProductName}', 'warning')
                    continue

                if product.ProductName in updated_products:
                    continue

                all_variants = db.query(Products).filter(
                    Products.ProductName == product.ProductName,
                    Products.IsArchived == False
                ).all()
                
                for variant in all_variants:
                    variant.MinimumQuantity = min_qty
                    updated_count += 1

                updated_products[product.ProductName] = {
                    'min_qty': min_qty,
                    'variant_count': len(all_variants)
                }
        
        db.commit()

        if updated_products:
            product_list = ', '.join([
                f"{name} ({info['variant_count']} variants)" 
                for name, info in updated_products.items()
            ])
            flash(f'Successfully updated minimum quantities for: {product_list}', 'success')
        else:
            flash('No changes were made.', 'info')
            
    except Exception as e:
        db.rollback()
        flash(f'Error updating minimum quantities: {str(e)}', 'danger')
    finally:
        db.close()
    
    return redirect(url_for('update_tables'))

    
@app.route('/admin/email-configuration', methods=['GET', 'POST'])
@admin_required
def email_configuration():
        """Admin page for email configuration"""
        session = get_db_session()
        
        try:
            if request.method == 'POST':
                # Get form data
                smtp_server = request.form.get('smtp_server')
                smtp_port = int(request.form.get('smtp_port', 587))
                encryption = request.form.get('encryption', 'tls')
                email_address = request.form.get('email_address')
                email_password = request.form.get('email_password')
                from_name = request.form.get('from_name', 'NFSL Inventory System')
                
                # Notification settings
                notify_transactions = request.form.get('notify_transactions') == 'on'
                notify_low_stock = request.form.get('notify_low_stock') == 'on'
                notify_expiry = request.form.get('notify_expiry') == 'on'
                recipient_emails = request.form.get('recipient_emails')
                
                # Validate required fields
                if not all([smtp_server, email_address, email_password, recipient_emails]):
                    flash('Please fill in all required fields', 'danger')
                    return redirect(url_for('email_configuration'))
                
                # Validate email format (basic check)
                if '@' not in email_address:
                    flash('Invalid email address', 'danger')
                    return redirect(url_for('email_configuration'))
                
                # Validate recipient emails
                recipients = [e.strip() for e in recipient_emails.split(',')]
                for email in recipients:
                    if '@' not in email:
                        flash(f'Invalid recipient email: {email}', 'danger')
                        return redirect(url_for('email_configuration'))
                
                # Deactivate any existing configurations
                existing_configs = session.query(EmailConfiguration).filter_by(IsActive=True).all()
                for config in existing_configs:
                    config.IsActive = False
                
                # Create new configuration
                new_config = EmailConfiguration(
                    SMTPServer=smtp_server,
                    SMTPPort=smtp_port,
                    Encryption=encryption,
                    EmailAddress=email_address,
                    EmailPassword=email_password,  # TODO: Encrypt this in production
                    FromName=from_name,
                    NotifyTransactions=notify_transactions,
                    NotifyLowStock=notify_low_stock,
                    NotifyExpiry=notify_expiry,
                    RecipientEmails=recipient_emails,
                    IsActive=True,
                    CreatedAt=datetime.utcnow(),
                    UpdatedAt=datetime.utcnow()
                    
                )
                
                session.add(new_config)
                session.commit()
                
                logger.info(f"Email configuration saved: {email_address}")
                flash('Email configuration saved successfully!', 'success')
                return redirect(url_for('email_configuration'))
            
            # GET request - load existing configuration
            config = EmailConfiguration.get_active_config(session)
            return render_template('email_configuration.html', config=config)
            
        except Exception as e:
            session.rollback()
            logger.error(f"Error in email configuration: {str(e)}")
            flash(f'Error saving configuration: {str(e)}', 'danger')
            return redirect(url_for('email_configuration'))
            
        finally:
            close_db_session(session)
    
    
@app.route('/admin/email-configuration/test', methods=['POST'])
@admin_required
def test_email():
        """Send a test email to verify configuration"""
        session = get_db_session()
        
        try:
            config = EmailConfiguration.get_active_config(session)
            
            if not config:
                return jsonify({
                    'success': False,
                    'message': 'No email configuration found. Please configure email settings first.'
                }), 400
            
            # Create email service and send test
            email_service = EmailService(config)
            result = email_service.send_test_email()
            
            if result['success']:
                logger.info("Test email sent successfully")
                return jsonify(result), 200
            else:
                logger.error("Test email failed")
                return jsonify(result), 500
                
        except Exception as e:
            logger.error(f"Error sending test email: {str(e)}")
            return jsonify({
                'success': False,
                'message': f'Error: {str(e)}'
            }), 500
            
        finally:
            close_db_session(session)
    
    
@app.route('/admin/email-configuration/delete', methods=['POST'])
@admin_required
def delete_email_configuration():
    session = get_db_session()
        
    try:
        config = EmailConfiguration.get_active_config(session)
            
        if config:
            config.IsActive = False
            session.commit()
            flash('Email configuration deleted successfully', 'success')
        else:
            flash('No active configuration found', 'warning')
            
        return redirect(url_for('email_configuration'))
            
    except Exception as e:
        session.rollback()
        logger.error(f"Error deleting configuration: {str(e)}")
        flash(f'Error deleting configuration: {str(e)}', 'danger')
        return redirect(url_for('email_configuration'))
            
    finally:
        close_db_session(session)

def send_transaction_notification(transaction_data):
    session = get_db_session()
    try:
        email_service = get_email_service(session)
        if email_service:
            return email_service.send_transaction_notification(transaction_data)
        return False
    except Exception as e:
        logger.error(f"Error sending transaction notification: {str(e)}")
        return False
    finally:
        close_db_session(session)



def send_low_stock_alert(low_stock_items):
    session = get_db_session()
    try:
        email_service = get_email_service(session)
        if email_service:
            return email_service.send_low_stock_alert(low_stock_items)
        return False
    except Exception as e:
        logger.error(f"Error sending low stock alert: {str(e)}")
        return False
    finally:
        close_db_session(session)


def send_expiry_alert(expiring_items):
    session = get_db_session()
    try:
        email_service = get_email_service(session)
        if email_service:
            return email_service.send_expiry_alert(expiring_items)
        return False
    except Exception as e:
        logger.error(f"Error sending expiry alert: {str(e)}")
        return False
    finally:
        close_db_session(session)


@app.route('/admin/files-management')
@admin_or_superuser_required
def files_management():
    """Admin/Superuser page for file management (export/import)"""
    return render_template('files_management.html')


@app.route('/admin/export-data/<data_type>')
@admin_or_superuser_required
def export_data(data_type):
    """Export data to Excel"""
    import pandas as pd
    from io import BytesIO
    from flask import send_file
    
    db = get_db()
    
    try:
        if data_type == 'products':
            products = db.query(Products).all()
            data = []
            for p in products:
                data.append({
                    'ItemID': p.ProductID,
                    'ItemName': p.ProductName,
                    'Category': p.category.CategoryName if p.category else None,
                    'Brand': p.brand.BrandNames if p.brand else None,
                    'Supplier': p.supplier.SupplierName if p.supplier else None,
                    'LotNumber': p.LotNumber,
                    'BatchNumber': p.BatchNumber,
                    'Quantity': float(p.Quantity) if p.Quantity else 0,
                    'UnitofMeasure': p.unit.Units if p.unit else None,
                    'MinimumQuantity': float(p.MinimumQuantity) if p.MinimumQuantity else None,
                    'UnitPrice': float(p.UnitPrice) if p.UnitPrice else None,
                    'ExpiryDate': p.ExpiryDate.strftime('%Y-%m-%d') if p.ExpiryDate else None,
                    'StorageLocation': p.storage_location.StorageLocation if p.storage_location else None,
                    'StorageCondition': p.storage_condition.StorageConditions if p.storage_condition else None,
                    'DateAdded': p.DateAdded.strftime('%Y-%m-%d') if p.DateAdded else None
                })
            df = pd.DataFrame(data)
            filename = 'items_export.xlsx'
            
        elif data_type == 'transactions':
            transactions = db.query(Transactions).all()
            data = []
            for t in transactions:
                data.append({
                    'TransactionID': t.TransactionID,
                    'Type': t.TransactionType,
                    'Date': t.TransactionDate.strftime('%Y-%m-%d %H:%M:%S'),
                    'ItemName': t.ProductName,
                    'Brand': t.BrandName,
                    'LotNumber': t.LotNumber,
                    'BatchNumber': t.BatchNumber,
                    'QuantityChange': float(t.QuantityChange),
                    'StaffInitials': t.StaffInitials,
                    # 'Purpose': t.Purpose,
                    'Purpose/Notes': t.Notes
                })
            df = pd.DataFrame(data)
            filename = 'transactions_export.xlsx'
            
        elif data_type == 'training':
            training_items = db.query(TrainingUse).all()
            data = []
            for item in training_items:
                data.append({
                    'ItemName': item.ProductName,
                    'Category': item.CategoryName,
                    'Brand': item.BrandName,
                    'LotNumber': item.LotNumber,
                    'BatchNumber': item.BatchNumber,
                    'Quantity': float(item.Quantity),
                    'Unit': item.Unit,
                    'DateMarked': item.DateMarked.strftime('%Y-%m-%d'),
                    'MarkedBy': item.MarkedBy,
                    'Notes': item.Notes
                })
            df = pd.DataFrame(data)
            filename = 'training_use_export.xlsx'
            
        elif data_type == 'disposed':
            disposed_items = db.query(DisposedItems).all()
            data = []
            for item in disposed_items:
                data.append({
                    'ItemName': item.ProductName,
                    'Category': item.CategoryName,
                    'Brand': item.BrandName,
                    'LotNumber': item.LotNumber,
                    'BatchNumber': item.BatchNumber,
                    'Quantity': float(item.Quantity),
                    'UnitofMeasure': item.Unit,
                    'HazardClass': item.HazardClass,
                    'DateDisposed': item.DateDisposed.strftime('%Y-%m-%d'),
                    'DisposedBy': item.DisposedBy,
                    'DisposalMethod': item.DisposalMethod,
                    'Notes': item.Notes
                })
            df = pd.DataFrame(data)
            filename = 'disposed_items_export.xlsx'
        
        else:
            flash('Invalid export type!', 'danger')
            return redirect(url_for('files_management'))
        
        output = BytesIO()
        with pd.ExcelWriter(output, engine='openpyxl') as writer:
            df.to_excel(writer, index=False, sheet_name='Data')
        output.seek(0)
        
        db.close()
        
        return send_file(
            output,
            mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            as_attachment=True,
            download_name=filename
        )
        
    except Exception as e:
        db.close()
        flash(f'Error exporting data: {str(e)}', 'danger')
        return redirect(url_for('files_management'))


@app.route('/admin/bulk-upload', methods=['POST'])
@admin_or_superuser_required
def bulk_upload():
    """Bulk upload products from Excel - accepts human-readable names and converts to IDs"""
    import pandas as pd
    
    if 'file' not in request.files:
        flash('No file uploaded!', 'danger')
        return redirect(url_for('files_management'))
    
    file = request.files['file']
    
    if file.filename == '':
        flash('No file selected!', 'danger')
        return redirect(url_for('files_management'))
    
    if not file.filename.endswith(('.xlsx', '.xls')):
        flash('Please upload an Excel file (.xlsx or .xls)!', 'danger')
        return redirect(url_for('files_management'))
    
    db = get_db()
    
    try:
        # Read Excel file
        df = pd.read_excel(file)
        
        # Validate required columns
        required_columns = ['ItemName', 'Category', 'QuantityReceived', 'ReceivedBy']
        missing_columns = [col for col in required_columns if col not in df.columns]
        
        if missing_columns:
            flash(f'Missing required columns: {", ".join(missing_columns)}', 'danger')
            db.close()
            return redirect(url_for('files_management'))
        
        success_count = 0
        error_count = 0
        errors = []
        
        for index, row in df.iterrows():
            try:
                # ====== VALIDATE AND CONVERT RECEIVED BY (REQUIRED) ======
                received_by = row.get('ReceivedBy')
                if pd.isna(received_by):
                    error_count += 1
                    errors.append(f"Row {index + 2}: ReceivedBy is required")
                    continue
                
                staff = db.query(StaffInitials).filter_by(StaffInitials=str(received_by).strip()).first()
                if not staff:
                    error_count += 1
                    errors.append(f"Row {index + 2}: Staff with initials '{received_by}' not found")
                    continue
                
                # ====== EXTRACT AND CONVERT ID FIELDS ======
                
                # ProductName (required)
                product_name = row.get('ItemName')
                if pd.isna(product_name):
                    error_count += 1
                    errors.append(f"Row {index + 2}: ProductName is required")
                    continue
                product_name = str(product_name).strip()
                
                # Category (required) - convert to CategoryID
                # CASE-INSENSITIVE: Use ilike for case-insensitive search
                category_name = row.get('Category')
                if pd.isna(category_name):
                    error_count += 1
                    errors.append(f"Row {index + 2}: Category is required")
                    continue
                category_name = str(category_name).strip()
                
                category = db.query(Categories).filter(
                    Categories.CategoryName.ilike(category_name)
                ).first()
                if not category:
                    error_count += 1
                    errors.append(f"Row {index + 2}: Category '{category_name}' not found")
                    continue
                category_id = category.CategoryID
                
                # BrandName (optional) - convert to BrandNameID
                # CASE-INSENSITIVE: Use ilike for case-insensitive search
                brand_id = None
                if pd.notna(row.get('BrandName')):
                    brand_name = str(row.get('BrandName')).strip()
                    brand = db.query(BrandNames).filter(
                        BrandNames.BrandNames.ilike(brand_name)
                    ).first()
                    if not brand:
                        error_count += 1
                        errors.append(f"Row {index + 2}: BrandName '{brand_name}' not found")
                        continue
                    brand_id = brand.BrandNameID
                
                # Supplier (optional) - convert to SupplierID
                # CASE-INSENSITIVE: Use ilike for case-insensitive search
                supplier_id = None
                if pd.notna(row.get('Supplier')):
                    supplier_name = str(row.get('Supplier')).strip()
                    supplier = db.query(Suppliers).filter(
                        Suppliers.SupplierName.ilike(supplier_name)
                    ).first()
                    if not supplier:
                        error_count += 1
                        errors.append(f"Row {index + 2}: Supplier '{supplier_name}' not found")
                        continue
                    supplier_id = supplier.SupplierID
                
                # Unit (optional) - convert to UnitID
                # CASE-INSENSITIVE: Use ilike for case-insensitive search
                unit_id = None
                if pd.notna(row.get('Unit')):
                    unit_name = str(row.get('Unit')).strip()
                    unit = db.query(UnitofMeasure).filter(
                        UnitofMeasure.Units.ilike(unit_name)
                    ).first()
                    if not unit:
                        error_count += 1
                        errors.append(f"Row {index + 2}: Unit '{unit_name}' not found")
                        continue
                    unit_id = unit.UnitID
                
                # HazardClass (optional) - convert to HazardClassID
                # CASE-INSENSITIVE: Use ilike for case-insensitive search
                hazard_class_id = None
                if pd.notna(row.get('HazardClass')):
                    hazard_class_name = str(row.get('HazardClass')).strip()
                    hazard_class = db.query(HazardClass).filter(
                        HazardClass.HazardClass.ilike(hazard_class_name)
                    ).first()
                    if not hazard_class:
                        error_count += 1
                        errors.append(f"Row {index + 2}: HazardClass '{hazard_class_name}' not found")
                        continue
                    hazard_class_id = hazard_class.HazardClassID
                
                # StorageCondition (optional) - convert to StorageConditionID
                # CASE-INSENSITIVE: Use ilike for case-insensitive search
                storage_condition_id = None
                if pd.notna(row.get('StorageCondition')):
                    storage_condition_name = str(row.get('StorageCondition')).strip()
                    storage_condition = db.query(StorageConditions).filter(
                        StorageConditions.StorageConditions.ilike(storage_condition_name)
                    ).first()
                    if not storage_condition:
                        error_count += 1
                        errors.append(f"Row {index + 2}: StorageCondition '{storage_condition_name}' not found")
                        continue
                    storage_condition_id = storage_condition.StorageConditionID
                
                # StorageLocation (optional) - convert to StorageLocationID
                # CASE-INSENSITIVE: Use ilike for case-insensitive search
                storage_location_id = None
                if pd.notna(row.get('StorageLocation')):
                    storage_location_name = str(row.get('StorageLocation')).strip()
                    storage_location = db.query(StorageLocation).filter(
                        StorageLocation.StorageLocation.ilike(storage_location_name)
                    ).first()
                    if not storage_location:
                        error_count += 1
                        errors.append(f"Row {index + 2}: StorageLocation '{storage_location_name}' not found")
                        continue
                    storage_location_id = storage_location.StorageLocationID
                
                # ====== EXTRACT OTHER FIELDS (NOT IDS) ======
                lot_number = str(row.get('LotNumber')).strip() if pd.notna(row.get('LotNumber')) else None
                batch_number = str(row.get('BatchNumber')).strip() if pd.notna(row.get('BatchNumber')) else None
                expiry_date = pd.to_datetime(row.get('ExpiryDate'), format='%d/%m/%Y') if pd.notna(row.get('ExpiryDate')) else None
                quantity_to_add = row.get('QuantityReceived', 0)
                minimum_quantity = row.get('MinimumQuantity') if pd.notna(row.get('MinimumQuantity')) else None
                unit_price = row.get('UnitPrice') if pd.notna(row.get('UnitPrice')) else None
                date_received = pd.to_datetime(row.get('DateReceived')) if pd.notna(row.get('DateReceived')) else None
                description = row.get('Description') if pd.notna(row.get('Description')) else None
                
                # ====== QUERY FOR EXISTING PRODUCT ======
                # Match by: ProductName, BrandNameID, LotNumber, BatchNumber, ExpiryDate, CategoryID
                existing_product = db.query(Products).filter(
                    Products.ProductName == product_name,
                    Products.BrandNameID == brand_id,
                    Products.LotNumber == lot_number,
                    Products.BatchNumber == batch_number,
                    Products.ExpiryDate == expiry_date,
                    Products.CategoryID == category_id
                ).first()
                
                if existing_product:
                    # ====== UPDATE EXISTING PRODUCT ======
                    old_quantity = existing_product.Quantity or 0
                    new_quantity = old_quantity + quantity_to_add
                    existing_product.Quantity = new_quantity
                    existing_product.QuantityReceived = (existing_product.QuantityReceived or 0) + quantity_to_add
                    
                    # Update optional fields if provided
                    if supplier_id is not None:
                        existing_product.SupplierID = supplier_id
                    if unit_id is not None:
                        existing_product.UnitID = unit_id
                    if hazard_class_id is not None:
                        existing_product.HazardClassID = hazard_class_id
                    if storage_condition_id is not None:
                        existing_product.StorageConditionID = storage_condition_id
                    if storage_location_id is not None:
                        existing_product.StorageLocationID = storage_location_id
                    if minimum_quantity is not None:
                        existing_product.MinimumQuantity = minimum_quantity
                    if unit_price is not None:
                        existing_product.UnitPrice = unit_price
                    if description is not None:
                        existing_product.Description = description
                    
                    # Create transaction record for update
                    transaction = Transactions(
                        TransactionType='Receiving',
                        ProductID=existing_product.ProductID,
                        ProductName=existing_product.ProductName,
                        BrandName=existing_product.brand.BrandNames if existing_product.brand else None,
                        LotNumber=existing_product.LotNumber,
                        BatchNumber=existing_product.BatchNumber,
                        ExpiryDate=existing_product.ExpiryDate,
                        QuantityChange=quantity_to_add,
                        StorageLocation=existing_product.storage_location.StorageLocation if existing_product.storage_location else None,
                        StaffID=staff.StaffID,
                        StaffInitials=staff.StaffInitials,
                        Notes=f"Bulk upload update - Added {quantity_to_add} units (previous: {old_quantity}, new: {new_quantity})"
                    )
                    db.add(transaction)
                    
                else:
                    # ====== CREATE NEW PRODUCT ======
                    product = Products(
                        ProductName=product_name,
                        CategoryID=category_id,
                        BrandNameID=brand_id,
                        SupplierID=supplier_id,
                        UnitID=unit_id,
                        HazardClassID=hazard_class_id,
                        StorageConditionID=storage_condition_id,
                        StorageLocationID=storage_location_id,
                        LotNumber=lot_number,
                        BatchNumber=batch_number,
                        QuantityReceived=quantity_to_add,
                        Quantity=quantity_to_add,
                        MinimumQuantity=minimum_quantity,
                        UnitPrice=unit_price,
                        ExpiryDate=expiry_date,
                        DateReceived=date_received if date_received else pd.Timestamp.now(),
                        StaffID=staff.StaffID,
                        Description=description
                    )
                    
                    db.add(product)
                    db.flush()  # Get the ProductID
                    
                    # Create transaction record for new product
                    transaction = Transactions(
                        TransactionType='Receiving',
                        ProductID=product.ProductID,
                        ProductName=product.ProductName,
                        BrandName=product.brand.BrandNames if product.brand else None,
                        LotNumber=product.LotNumber,
                        BatchNumber=product.BatchNumber,
                        ExpiryDate=product.ExpiryDate,
                        QuantityChange=product.QuantityReceived,
                        StorageLocation=product.storage_location.StorageLocation if product.storage_location else None,
                        StaffID=staff.StaffID,
                        StaffInitials=staff.StaffInitials,
                        Notes=f"Bulk upload - New product: {product.Description}" if product.Description else "Bulk upload - New product"
                    )
                    db.add(transaction)
                
                success_count += 1
                
            except Exception as e:
                error_count += 1
                errors.append(f"Row {index + 2}: {str(e)}")
        
        db.commit()
        
        if success_count > 0:
            flash(f'Successfully processed {success_count} product(s)!', 'success')
        
        if error_count > 0:
            error_msg = f'Failed to process {error_count} product(s).'
            if len(errors) <= 5:
                error_msg += f' Errors: {"; ".join(errors)}'
            else:
                error_msg += f' First 5 errors: {"; ".join(errors[:5])}'
            flash(error_msg, 'warning')
        
    except Exception as e:
        db.rollback()
        flash(f'Error processing file: {str(e)}', 'danger')
    finally:
        db.close()
    
    return redirect(url_for('files_management'))


# ==================== Helper Function for Creating Transactions ====================

def create_transaction(db, transaction_type, product, staff, quantity_change, purpose=None, notes=None):
    """
    Create a transaction record
    """
    transaction = Transactions(
        TransactionType=transaction_type,
        ProductID=product.ProductID,
        ProductName=product.ProductName,
        BrandName=product.brand.BrandNames if product.brand else None,
        LotNumber=product.LotNumber,
        BatchNumber=product.BatchNumber,
        ExpiryDate=product.ExpiryDate,
        QuantityChange=quantity_change,
        StorageLocation=product.storage_location.StorageLocation if product.storage_location else None,
        StaffID=staff.StaffID,
        StaffInitials=staff.StaffInitials,
        Purpose=purpose,
        Notes=notes
    )
    db.add(transaction)
    return transaction


# ==================== Seed Functions ====================

def seed_admin():
    """Create default admin account"""
    db = get_db()
    admin = db.query(User).filter_by(Username='admin', Role='admin').first()
    if not admin:
        admin = User(Username='admin', Role='admin')
        admin.set_password('admin123')  
        db.add(admin)
        db.commit()
        print("Default admin account created (username: admin, password: admin123)")
    db.close()

def seed_categories():
    db = get_db()
    # default_categories = [
    #     "Consumable", "Reagent", "Antibiotic", "Control Strain",
    #     "Stationary", "Glassware", "Plasticware", "Kits", "Media", "Equipment"
    # ]
    default_categories = [
        
    ]
    
    for name in default_categories:
        exists = db.query(Categories).filter_by(CategoryName=name).first()
        if not exists:
            db.add(Categories(CategoryName=name))
    db.commit()
    db.close()

def seed_brands():
    db = get_db()
    # default_brands = [
    #     "BD DIFCO™", "CHROMAGAR™", "HIMEDIA®", "NEOGEN®", "LIOFILCHEM®",
    #     "OXOID", "SIGMA-ALDRICH®", "VWR®", "RENEL", "EPJEN Scientific Co.", "BioLine", "N/A"
    # ]
    default_brands = [
       
    ]
    
    for name in default_brands:
        exists = db.query(BrandNames).filter_by(BrandNames=name).first()
        if not exists:
            db.add(BrandNames(BrandNames=name))
    db.commit()
    db.close()

def seed_suppliers():
    db = get_db()
    default_suppliers = [
        {"SupplierName": "Mandriva Enterprise", "Phone": None},
        {"SupplierName": "Benburto Enterprise Limited", "Phone": None}
    ]
    
    for supplier_data in default_suppliers:
        exists = db.query(Suppliers).filter_by(SupplierName=supplier_data["SupplierName"]).first()
        if not exists:
            db.add(Suppliers(SupplierName=supplier_data["SupplierName"], Phone=supplier_data["Phone"]))
    db.commit()
    db.close()

def seed_staff():
    db = get_db()
    default_staff = [
        {"StaffInitials": "EGA", "FullName": "Emmanuel Gameli Adzaworlu"},
        {"StaffInitials": "BJ", "FullName": "Joseph Bosumtwe"},
        {"StaffInitials": "LDA", "FullName": "Lovelace Darko"}
    ]
    
    for staff_data in default_staff:
        exists = db.query(StaffInitials).filter_by(StaffInitials=staff_data["StaffInitials"]).first()
        if not exists:
            db.add(StaffInitials(StaffInitials=staff_data["StaffInitials"], FullName=staff_data["FullName"]))
    db.commit()
    db.close()

def seed_unit_of_measure():
    db = get_db()
    default_units = [
        {"UnitName": "Packs"}, {"UnitName": "Bottles"}, {"UnitName": "Tube"},
        {"UnitName": "L"}, {"UnitName": "mL"}, {"UnitName": "μg"}, {"UnitName": "Pcs"}, {"UnitName": "Kg"}
    ]
    
    for unit_data in default_units:
        exists = db.query(UnitofMeasure).filter_by(Units=unit_data["UnitName"]).first()
        if not exists:
            db.add(UnitofMeasure(Units=unit_data["UnitName"]))
    db.commit()
    db.close()

def seed_hazard_class():
    db = get_db()
    default_hazards = [
        {"HazardClassName": "Flammable"}, {"HazardClassName": "Corrosive"},
        {"HazardClassName": "Toxic"}, {"HazardClassName": "Biohazard"},
        {"HazardClassName": "N/A"}, {"HazardClassName": "Explosive"}, {"HazardClassName": "Biological"}
    ]
    
    for hazard_data in default_hazards:
        exists = db.query(HazardClass).filter_by(HazardClass=hazard_data["HazardClassName"]).first()
        if not exists:
            db.add(HazardClass(HazardClass=hazard_data["HazardClassName"]))
    db.commit()
    db.close()

def seed_storage_condition():
    db = get_db()
    default_conditions = [
        {"ConditionName": "2–8°C"}, {"ConditionName": "-20°C"}, {"ConditionName": "RT"},
        {"ConditionName": "Protected from light"}, {"ConditionName": "-80°C"}, {"ConditionName": "N/A"}
    ]
    
    for condition_data in default_conditions:
        exists = db.query(StorageConditions).filter_by(StorageConditions=condition_data["ConditionName"]).first()
        if not exists:
            db.add(StorageConditions(StorageConditions=condition_data["ConditionName"]))
    db.commit()
    db.close()

def seed_storage_location():
    db = get_db()
    # default_locations = [
    #     {"LocationName": "2–8°C Fridge NFSL"}, {"LocationName": "-20°C Freezer NFSL"},
    #     {"LocationName": "Stores"}, {"LocationName": "Bacteriology Lab"},
    #     {"LocationName": "Media Preparation Lab"}, {"LocationName": "Office"},
    #     {"LocationName": "NFSL Annex"}, {"LocationName": "NFSL Training Room"}, {"LocationName": "-80°C Freezer"}
    # ]
    default_locations = []
    
    for location_data in default_locations:
        exists = db.query(StorageLocation).filter_by(StorageLocation=location_data["LocationName"]).first()
        if not exists:
            db.add(StorageLocation(StorageLocation=location_data["LocationName"]))
    db.commit()
    db.close()


# ==================== Routes ====================

@app.route('/')
@login_required
def index():
    db = get_db()
    total_products = db.query(Products).count()
    low_stock = db.query(Products).filter(Products.Quantity <= Products.MinimumQuantity).count()
    expired = db.query(Products).filter(
        Products.ExpiryDate < datetime.now(),
        Products.IsArchived == False
    ).count()
    total_categories = db.query(Products.CategoryID).distinct().count()
    
    try:
        recent_transactions = db.query(Transactions).options(
            joinedload(Transactions.product),
            joinedload(Transactions.staff)
        ).order_by(
            Transactions.TransactionDate.desc()
        ).limit(5).all()
    except Exception as e:
        print(f"Query Error: {e}")
        recent_transactions = []
    
    response = render_template('index.html', 
                             total_products=total_products,
                             low_stock=low_stock,
                             expired=expired,
                             total_categories=total_categories,
                             recent_transactions=recent_transactions, now=datetime.now())
    db.close()
    return response

@app.route('/products')
@login_required
def products():
    """List all products"""
    db = get_db()
    page = request.args.get('page', 1, type=int)
    search = request.args.get('search', '').strip()
    category_filter = request.args.get('category', '')
    brand_filter = request.args.get('brand', '')
    location_filter = request.args.get('location', '')
    
    query = db.query(Products).options(
        joinedload(Products.category),
        joinedload(Products.brand),
        joinedload(Products.unit),
        joinedload(Products.supplier),
        joinedload(Products.hazard_class),
        joinedload(Products.storage_condition),
        joinedload(Products.storage_location),
        joinedload(Products.staff)
    ).order_by(Products.DateAdded.desc())
    
    # Apply search filter
    if search:
        query = query.filter(Products.ProductName.ilike(f'%{search}%'))
    
    # Apply category filter
    if category_filter:
        query = query.filter(Products.CategoryID == category_filter)
    
    # Apply brand filter
    if brand_filter:
        query = query.filter(Products.BrandNameID == brand_filter)
    
    # Apply location filter
    if location_filter:
        query = query.filter(Products.StorageLocationID == location_filter)
    
    total = query.count()
    products_list = query.offset((page - 1) * 20).limit(20).all()
    
    # When searching, get aggregated summary of all matching products
    summary_data = []
    if search:
        summary_query = db.query(
            Products.ProductName,
            func.sum(Products.Quantity).label('TotalQuantity')
        ).filter(
            Products.ProductName.ilike(f'%{search}%')
        ).group_by(Products.ProductName).all()
        
        for item in summary_query:
            summary_data.append({
                'name': item.ProductName,
                'total_stock': item.TotalQuantity
            })
    
    class Pagination:
        def __init__(self, items, page, per_page, total):
            self.items = items
            self.page = page
            self.per_page = per_page
            self.total = total
            self.pages = (total + per_page - 1) // per_page
            self.has_prev = page > 1
            self.has_next = page < self.pages
            self.prev_num = page - 1 if self.has_prev else None
            self.next_num = page + 1 if self.has_next else None
            self.start = (page - 1) * per_page + 1
            self.end = min(page * per_page, total)
        
        def iter_pages(self):
            left_edge = max(1, self.page - 2)
            right_edge = min(self.pages + 1, self.page + 3)
            for page_num in range(left_edge, right_edge):
                if page_num == 1 or page_num == self.pages:
                    yield page_num
                elif page_num == self.page:
                    yield page_num
                elif page_num == left_edge + 1 or page_num == right_edge - 1:
                    yield page_num
    
    paginated = Pagination(products_list, page, 20, total)
    paginated.items = products_list
    
    # Get filter options for dropdowns
    categories = db.query(Categories).all()
    brands = db.query(BrandNames).all()
    storage_locations = db.query(StorageLocation).all()
    
    db.close()
    
    return render_template('products.html', 
                         products=paginated, 
                         now=datetime.now(),
                         categories=categories,
                         brands=brands,
                         storage_locations=storage_locations,
                         is_search=bool(search),
                         summary_data=summary_data)

@app.route('/product/new', methods=['GET', 'POST'])
@login_required
def add_product():
    """Add new product"""
    db = get_db()
    
    if request.method == 'POST':
        try:
            from decimal import Decimal
            
            # Safely convert to Decimal, handling empty strings
            quantity_received_str = request.form.get('QuantityReceived', '0').strip()
            quantity_received = Decimal(quantity_received_str) if quantity_received_str else Decimal(0)
            
            unit_price_str = request.form.get('UnitPrice', '0').strip()
            unit_price = Decimal(unit_price_str) if unit_price_str else Decimal(0)
            
            total_cost = quantity_received * unit_price
            
            # Get form data
            product_name = request.form['ProductName']
            lot_number = request.form.get('LotNumber')
            batch_number = request.form.get('BatchNumber')
            supplier_id = request.form.get('SupplierID') or None
            expiry_date = None
            
            if request.form.get('ExpiryDate'):
                expiry_date = datetime.strptime(request.form['ExpiryDate'], '%Y-%m-%d')
            
            # Get new fields
            inspection_done = request.form.get('InspectionDone') or None
            source_of_item = request.form.get('SourceOfItem') or None
            donor_name = request.form.get('DonorName') or None
            purchased_by = request.form.get('PurchasedBy') or None
            
            # Handle MinimumQuantity
            min_qty_str = request.form.get('MinimumQuantity', '').strip()
            minimum_quantity = Decimal(min_qty_str) if min_qty_str else None
            
            # Check if product already exists based on Name, Lot Number, Batch Number, Expiry Date, and Supplier
            existing_product = db.query(Products).filter(
                Products.ProductName == product_name,
                Products.LotNumber == lot_number,
                Products.BatchNumber == batch_number,
                Products.ExpiryDate == expiry_date,
                Products.SupplierID == supplier_id
            ).first()
            
            if existing_product:
                # Product exists - UPDATE the quantity
                existing_product.Quantity += quantity_received
                existing_product.QuantityReceived += quantity_received
                
                # Update total cost based on new total quantity
                existing_product.TotalCost = existing_product.Quantity * existing_product.UnitPrice
                
                # Update DateAdded to current time so it appears at the top
                existing_product.DateAdded = datetime.utcnow()
                
                # Update Description/Notes to the newest note
                if request.form.get('Description'):
                    existing_product.Description = request.form.get('Description')
                
                # Update new fields
                if inspection_done:
                    existing_product.InspectionDone = inspection_done
                if source_of_item:
                    existing_product.SourceOfItem = source_of_item
                if donor_name:
                    existing_product.DonorName = donor_name
                if purchased_by:
                    existing_product.PurchasedBy = purchased_by
                
                # Optionally update other fields if needed (like storage location, etc.)
                if request.form.get('StorageLocationID'):
                    existing_product.StorageLocationID = request.form.get('StorageLocationID')
                
                product = existing_product
                flash(f'Product {product.ProductName} quantity updated! Added {quantity_received} units.', 'success')
            else:
                # Product doesn't exist - CREATE new entry
                product = Products(
                    ProductName=product_name,
                    CategoryID=request.form['CategoryID'],
                    BrandNameID=request.form.get('BrandNameID') or None,
                    SupplierID=supplier_id,
                    UnitID=request.form.get('UnitID') or None,
                    HazardClassID=request.form.get('HazardClassID') or None,
                    StorageConditionID=request.form.get('StorageConditionID') or None,
                    StorageLocationID=request.form.get('StorageLocationID') or None,
                    LotNumber=lot_number,
                    BatchNumber=batch_number,
                    QuantityReceived=quantity_received,
                    Quantity=quantity_received,
                    QuantityperUnit=request.form.get('QuantityperUnit'),
                    MinimumQuantity=minimum_quantity,
                    UnitPrice=unit_price,
                    TotalCost=total_cost,
                    StaffID=request.form.get('StaffID') or None,
                    Description=request.form.get('Description'),
                    ExpiryDate=expiry_date,
                    # Add new fields
                    InspectionDone=inspection_done,
                    SourceOfItem=source_of_item,
                    DonorName=donor_name,
                    PurchasedBy=purchased_by
                )
                
                if request.form.get('DateReceived'):
                    product.DateReceived = datetime.strptime(request.form['DateReceived'], '%Y-%m-%d')
                
                db.add(product)
                flash(f'New product {product.ProductName} added successfully!', 'success')
            
            db.flush()  # Flush to get the ProductID
            
            # Get staff information
            staff = db.query(StaffInitials).filter_by(StaffID=request.form.get('StaffID')).first()
            
            # Create transaction record for receiving
            if staff:
                transaction = Transactions(
                    TransactionType='Receiving',
                    ProductID=product.ProductID,
                    ProductName=product.ProductName,
                    BrandName=product.brand.BrandNames if product.brand else None,
                    LotNumber=product.LotNumber,
                    BatchNumber=product.BatchNumber,
                    ExpiryDate=product.ExpiryDate,
                    QuantityChange=quantity_received,
                    StorageLocation=product.storage_location.StorageLocation if product.storage_location else None,
                    StaffID=staff.StaffID,
                    StaffInitials=staff.StaffInitials,
                    Notes=request.form.get('Description')
                )
                db.add(transaction)
            
            db.commit()

            # Send email for receiving
            if staff:
                try:
                    send_transaction_notification({
                        'type': 'Receiving',
                        'product_name': product.ProductName,
                        'brand': product.brand.BrandNames if product.brand else 'N/A',
                        'quantity': float(quantity_received),
                        'staff': staff.StaffInitials,
                        'date': datetime.now(),
                        'notes': request.form.get('Description') or None
                    })
                except Exception as e:
                    logger.error(f"Email error: {e}")

            db.close()
            return redirect(url_for('products'))
        except Exception as e:
            db.rollback()
            flash(f'Error adding product: {str(e)}', 'danger')
            print(f"Full error: {e}")  # For debugging
            import traceback
            traceback.print_exc()  # Print full stack trace
            db.close()
    
    categories = db.query(Categories).all()
    brands = db.query(BrandNames).all()
    suppliers = db.query(Suppliers).all()
    units = db.query(UnitofMeasure).all()
    hazard_classes = db.query(HazardClass).all()
    storage_conditions = db.query(StorageConditions).all()
    storage_locations = db.query(StorageLocation).all()
    staff_list = db.query(StaffInitials).all()
    
    # Get current logged-in user's staff information
    current_staff_id = session.get('staff_id')
    current_user_obj = None
    
    if current_staff_id:
        current_user_obj = db.query(StaffInitials).filter_by(StaffID=current_staff_id).first()
    
    db.close()
    
    return render_template('add_product.html',
                         categories=categories,
                         brands=brands,
                         suppliers=suppliers,
                         units=units,
                         hazard_classes=hazard_classes,
                         storage_conditions=storage_conditions,
                         storage_locations=storage_locations,
                         staff_list=staff_list,
                         current_user=current_user_obj)

@app.route('/product/<int:product_id>', methods=['GET', 'POST'])
@login_required
def edit_product(product_id):
    """Edit product"""
    db = get_db()
    product = db.query(Products).filter_by(ProductID=product_id).first()
    
    if not product:
        db.close()
        return render_template('404.html'), 404
    
    if request.method == 'POST':
        try:
            from decimal import Decimal
            
            # Update basic fields
            product.ProductName = request.form['ProductName']
            product.CategoryID = request.form['CategoryID']
            product.BrandNameID = request.form.get('BrandNameID') or None
            product.SupplierID = request.form.get('SupplierID') or None
            product.UnitID = request.form.get('UnitID') or None
            product.HazardClassID = request.form.get('HazardClassID') or None
            product.StorageConditionID = request.form.get('StorageConditionID') or None
            product.StorageLocationID = request.form.get('StorageLocationID') or None
            product.LotNumber = request.form.get('LotNumber')
            product.BatchNumber = request.form.get('BatchNumber')
            
            # Update quantity fields with safe decimal conversion
            qty_str = request.form.get('Quantity', '0').strip()
            product.Quantity = Decimal(qty_str) if qty_str else Decimal(0)
            
            product.QuantityperUnit = request.form.get('QuantityperUnit')
            
            min_qty_str = request.form.get('MinimumQuantity', '').strip()
            product.MinimumQuantity = Decimal(min_qty_str) if min_qty_str else None
            
            unit_price_str = request.form.get('UnitPrice', '').strip()
            product.UnitPrice = Decimal(unit_price_str) if unit_price_str else None
            
            # Update total cost if both quantity and unit price exist
            if product.Quantity and product.UnitPrice:
                product.TotalCost = product.Quantity * product.UnitPrice
            
            product.Description = request.form.get('Description')
            
            # Update expiry date
            if request.form.get('ExpiryDate'):
                product.ExpiryDate = datetime.strptime(request.form['ExpiryDate'], '%Y-%m-%d')
            else:
                product.ExpiryDate = None
            
            # Update NEW FIELDS
            product.InspectionDone = request.form.get('InspectionDone') or None
            product.SourceOfItem = request.form.get('SourceOfItem') or None
            product.DonorName = request.form.get('DonorName') or None
            product.PurchasedBy = request.form.get('PurchasedBy') or None
            
            db.commit()
            flash(f'Product {product.ProductName} updated successfully!', 'success')
            db.close()
            return redirect(url_for('products'))
        except Exception as e:
            db.rollback()
            flash(f'Error updating product: {str(e)}', 'danger')
            print(f"Error details: {e}")
            import traceback
            traceback.print_exc()
    
    categories = db.query(Categories).all()
    brands = db.query(BrandNames).all()
    suppliers = db.query(Suppliers).all()
    units = db.query(UnitofMeasure).all()
    hazard_classes = db.query(HazardClass).all()
    storage_conditions = db.query(StorageConditions).all()
    storage_locations = db.query(StorageLocation).all()
    
    db.close()
    
    return render_template('edit_product.html',
                         product=product,
                         categories=categories,
                         brands=brands,
                         suppliers=suppliers,
                         units=units,
                         hazard_classes=hazard_classes,
                         storage_conditions=storage_conditions,
                         storage_locations=storage_locations,
                         now=datetime.now())

@app.route('/delete-product/<int:product_id>', methods=['POST'])
@login_required
def delete_product(product_id):
    """Delete a product and its related transactions"""
    db = get_db()
    try:
        product = db.query(Products).filter(Products.ProductID == product_id).first()
        
        if not product:
            return jsonify({'success': False, 'message': 'Product not found'}), 404
        
        product_name = product.ProductName
        
        # Delete associated transactions first
        db.query(Transactions).filter(Transactions.ProductID == product_id).delete()
        
        # Delete the product
        db.delete(product)
        db.commit()
        
        return jsonify({
            'success': True, 
            'message': f'Product "{product_name}" has been deleted successfully.'
        }), 200
    except Exception as e:
        db.rollback()
        return jsonify({
            'success': False, 
            'message': f'Error: {str(e)}'
        }), 500
    finally:
        db.close()

# @app.route('/issuing', methods=['GET', 'POST'])
# @login_required
# def issue_item():
#     """Issue items from inventory"""
#     db = get_db()
    
#     if request.method == 'POST':
#         try:
#             from decimal import Decimal
            
#             product_id = request.form.get('ProductID')
#             quantity_to_issue = Decimal(request.form.get('Quantity', 0))
#             staff_id = request.form.get('StaffID')
#             purpose = request.form.get('Purpose')

#             product = db.query(Products).filter_by(ProductID=product_id).first()
            
#             if not product:
#                 flash('Product not found!', 'danger')
#                 db.close()
#                 return redirect(url_for('transactions'))
            
#             if product.Quantity < quantity_to_issue:
#                 flash(f'Insufficient stock! Available: {product.Quantity}', 'danger')
#                 db.close()
#                 return redirect(url_for('issue_item'))
            
#             product.Quantity -= quantity_to_issue
            
#             staff = db.query(StaffInitials).filter_by(StaffID=staff_id).first()
            
#             if staff:
#                 transaction = Transactions(
#                     TransactionType='Issuing',
#                     ProductID=product.ProductID,
#                     ProductName=product.ProductName,
#                     BrandName=product.brand.BrandNames if product.brand else None,
#                     LotNumber=product.LotNumber,
#                     BatchNumber=product.BatchNumber,
#                     ExpiryDate=product.ExpiryDate,
#                     QuantityChange=-quantity_to_issue,  
#                     StorageLocation=product.storage_location.StorageLocation if product.storage_location else None,
#                     StaffID=staff.StaffID,
#                     StaffInitials=staff.StaffInitials,
#                     Notes=purpose
#                 )
#                 db.add(transaction)
            
#             db.commit()

#             # Send email for issuing
#             if staff:
#                 try:
#                     send_transaction_notification({
#                         'type': 'Issuing',
#                         'product_name': product.ProductName,
#                         'brand': product.brand.BrandNames if product.brand else 'N/A',
#                         'quantity': float(quantity_to_issue),
#                         'staff': staff.StaffInitials,
#                         'date': datetime.now(),
#                         'purpose': purpose
#                     })
#                 except Exception as e:
#                     logger.error(f"Email error: {e}")

#             flash(f'Successfully issued {quantity_to_issue} units of {product.ProductName}!', 'success')
#             db.close()
#             return redirect(url_for('transactions'))
            
#         except Exception as e:
#             db.rollback()
#             flash(f'Error issuing item: {str(e)}', 'danger')
#             db.close()
#             return redirect(url_for('issue_item'))

#     categories = db.query(Categories).all()
#     products_query = db.query(Products).options(
#         joinedload(Products.brand),
#         joinedload(Products.unit),
#         joinedload(Products.storage_location),
#         joinedload(Products.storage_condition)
#     ).all()
#     staff_list = db.query(StaffInitials).all()
    
#     # Get current logged-in user's staff information
#     current_staff_id = session.get('staff_id')
#     current_user_obj = None
    
#     if current_staff_id:
#         current_user_obj = db.query(StaffInitials).filter_by(StaffID=current_staff_id).first()
    
#     products_data = []
#     for product in products_query:
#         product_dict = {
#             'ProductID': product.ProductID,
#             'ProductName': product.ProductName,
#             'CategoryID': product.CategoryID,
#             'BrandNameID': product.BrandNameID if product.BrandNameID else None,
#             'brand_name': product.brand.BrandNames if product.brand else None,
#             'Quantity': float(product.Quantity) if product.Quantity else 0,
#             'unit': product.unit.Units if product.unit else None,
#             'ExpiryDate': product.ExpiryDate.isoformat() if product.ExpiryDate else None,
#             'LotNumber': product.LotNumber,
#             'BatchNumber': product.BatchNumber,
#             'StorageLocation': product.storage_location.StorageLocation if product.storage_location else None,
#             'StorageCondition': product.storage_condition.StorageConditions if product.storage_condition else None
#         }
#         products_data.append(product_dict)
    
#     db.close()
    
#     return render_template('issuing.html',
#                          categories=categories,
#                          products=products_data,
#                          staff_list=staff_list,
#                          current_user=current_user_obj)


@app.route('/issuing', methods=['GET', 'POST'])
@login_required
def issue_item():
    """Issue items from inventory"""
    db = get_db()

    if request.method == 'POST':
        try:
            from decimal import Decimal
            import threading

            product_id = request.form.get('ProductID')
            quantity_to_issue = Decimal(request.form.get('Quantity', 0))
            staff_id = request.form.get('StaffID')
            purpose = request.form.get('Purpose')

            product = db.query(Products).filter_by(ProductID=product_id).first()

            if not product:
                flash('Product not found!', 'danger')
                db.close()
                return redirect(url_for('transactions'))

            if product.Quantity < quantity_to_issue:
                flash(f'Insufficient stock! Available: {product.Quantity}', 'danger')
                db.close()
                return redirect(url_for('issue_item'))

            # Deduct quantity
            product.Quantity -= quantity_to_issue

            staff = db.query(StaffInitials).filter_by(StaffID=staff_id).first()

            # Prepare email data BEFORE commit
            email_data = None

            if staff:
                transaction = Transactions(
                    TransactionType='Issuing',
                    ProductID=product.ProductID,
                    ProductName=product.ProductName,
                    BrandName=product.brand.BrandNames if product.brand else None,
                    LotNumber=product.LotNumber,
                    BatchNumber=product.BatchNumber,
                    ExpiryDate=product.ExpiryDate,
                    QuantityChange=-quantity_to_issue,
                    StorageLocation=product.storage_location.StorageLocation if product.storage_location else None,
                    StaffID=staff.StaffID,
                    StaffInitials=staff.StaffInitials,
                    Notes=purpose
                )
                db.add(transaction)

                # Extract all values now (avoid ORM access after commit)
                email_data = {
                    'type': 'Issuing',
                    'product_name': product.ProductName,
                    'brand': product.brand.BrandNames if product.brand else 'N/A',
                    'quantity': float(quantity_to_issue),
                    'staff': staff.StaffInitials,
                    'date': datetime.now(),
                    'purpose': purpose
                }

            # Commit database changes
            db.commit()
            db.close()

            # Send email AFTER DB is fully done (background thread)
            if email_data:
                try:
                    threading.Thread(
                        target=send_transaction_notification,
                        args=(email_data,),
                        daemon=True
                    ).start()
                except Exception as e:
                    logger.error(f"Email thread error: {e}")

            flash(f'Successfully issued {quantity_to_issue} units of {email_data["product_name"] if email_data else product.ProductName}!', 'success')
            return redirect(url_for('transactions'))

        except Exception as e:
            db.rollback()
            db.close()
            flash(f'Error issuing item: {str(e)}', 'danger')
            return redirect(url_for('issue_item'))

    # ================= GET REQUEST =================

    categories = db.query(Categories).all()
    products_query = db.query(Products).options(
        joinedload(Products.brand),
        joinedload(Products.unit),
        joinedload(Products.storage_location),
        joinedload(Products.storage_condition)
    ).all()

    staff_list = db.query(StaffInitials).all()

    current_staff_id = session.get('staff_id')
    current_user_obj = None

    if current_staff_id:
        current_user_obj = db.query(StaffInitials).filter_by(
            StaffID=current_staff_id
        ).first()

    products_data = []
    for product in products_query:
        products_data.append({
            'ProductID': product.ProductID,
            'ProductName': product.ProductName,
            'CategoryID': product.CategoryID,
            'BrandNameID': product.BrandNameID if product.BrandNameID else None,
            'brand_name': product.brand.BrandNames if product.brand else None,
            'Quantity': float(product.Quantity) if product.Quantity else 0,
            'unit': product.unit.Units if product.unit else None,
            'ExpiryDate': product.ExpiryDate.isoformat() if product.ExpiryDate else None,
            'LotNumber': product.LotNumber,
            'BatchNumber': product.BatchNumber,
            'StorageLocation': product.storage_location.StorageLocation if product.storage_location else None,
            'StorageCondition': product.storage_condition.StorageConditions if product.storage_condition else None
        })

    db.close()

    return render_template(
        'issuing.html',
        categories=categories,
        products=products_data,
        staff_list=staff_list,
        current_user=current_user_obj
    )


@app.route('/issuing-history')
@login_required
def issuing_history():
    """View all issuing records"""
    db = get_db()
    page = request.args.get('page', 1, type=int)
    search = request.args.get('search', '')
    category_filter = request.args.get('category', '')
    staff_filter = request.args.get('staff', '')
    date_from = request.args.get('date_from', '')
    date_to = request.args.get('date_to', '')
    
    # Base query
    query = db.query(Issuing).order_by(Issuing.IssuingDate.desc())
    
    # Apply search filter
    if search:
        query = query.filter(Issuing.ItemName.ilike(f'%{search}%'))
    
    # Apply category filter
    if category_filter:
        query = query.filter(Issuing.Category == category_filter)
    
    # Apply staff filter
    if staff_filter:
        query = query.filter(Issuing.IssuedBy == staff_filter)
    
    # Apply date range filter
    if date_from:
        date_from_obj = datetime.strptime(date_from, '%Y-%m-%d')
        query = query.filter(Issuing.IssuingDate >= date_from_obj)
    
    if date_to:
        date_to_obj = datetime.strptime(date_to, '%Y-%m-%d')
        # Add one day to include the entire day
        date_to_obj = date_to_obj + timedelta(days=1)
        query = query.filter(Issuing.IssuingDate < date_to_obj)
    
    total = query.count()
    issuing_records = query.offset((page - 1) * 20).limit(20).all()
    
    # Create pagination object
    class Pagination:
        def __init__(self, items, page, per_page, total):
            self.items = items
            self.page = page
            self.per_page = per_page
            self.total = total
            self.pages = (total + per_page - 1) // per_page
            self.has_prev = page > 1
            self.has_next = page < self.pages
            self.prev_num = page - 1 if self.has_prev else None
            self.next_num = page + 1 if self.has_next else None
            self.start = (page - 1) * per_page + 1
            self.end = min(page * per_page, total)
        
        def iter_pages(self):
            left_edge = max(1, self.page - 2)
            right_edge = min(self.pages + 1, self.page + 3)
            for page_num in range(left_edge, right_edge):
                yield page_num
    
    paginated = Pagination(issuing_records, page, 20, total)
    
    # Get unique categories and staff for filters
    categories = db.query(Issuing.Category).distinct().filter(Issuing.Category.isnot(None)).all()
    categories = [c[0] for c in categories]
    
    staff_list = db.query(Issuing.IssuedBy).distinct().all()
    staff_list = [s[0] for s in staff_list]
    
    db.close()
    
    return render_template('issuing_history.html',
                         issuing_records=paginated,
                         categories=categories,
                         staff_list=staff_list,
                         now=datetime.now())

@app.route('/transactions')
@login_required
def transactions():
    """View all transactions (both receiving and issuing)"""
    db = get_db()
    page = request.args.get('page', 1, type=int)
    search = request.args.get('search', '')
    transaction_type_filter = request.args.get('type', '')
    
    # Base query
    query = db.query(Transactions).options(
        joinedload(Transactions.product)
    ).order_by(Transactions.TransactionDate.desc())
    
    # Apply search filter
    if search:
        query = query.filter(Transactions.ProductName.ilike(f'%{search}%'))
    
    # Apply transaction type filter
    if transaction_type_filter:
        query = query.filter(Transactions.TransactionType == transaction_type_filter)
    
    total = query.count()
    transactions_list = query.offset((page - 1) * 20).limit(20).all()
    
    class Pagination:
        def __init__(self, items, page, per_page, total):
            self.items = items
            self.page = page
            self.per_page = per_page
            self.total = total
            self.pages = (total + per_page - 1) // per_page
            self.has_prev = page > 1
            self.has_next = page < self.pages
            self.prev_num = page - 1 if self.has_prev else None
            self.next_num = page + 1 if self.has_next else None
            self.start = (page - 1) * per_page + 1
            self.end = min(page * per_page, total)
        
        def iter_pages(self):
            left_edge = max(1, self.page - 2)
            right_edge = min(self.pages + 1, self.page + 3)
            for page_num in range(left_edge, right_edge):
                if page_num == 1 or page_num == self.pages:
                    yield page_num
                elif page_num == self.page:
                    yield page_num
                elif page_num == left_edge + 1 or page_num == right_edge - 1:
                    yield page_num
    
    paginated = Pagination(transactions_list, page, 20, total)
    paginated.items = transactions_list
    
    db.close()
    
    return render_template('transactions.html',
                         transactions=paginated,
                         now=datetime.now())


@app.route('/api/low-stock')
@login_required
def api_low_stock():
    """API endpoint for low stock items"""
    db = get_db()
    try:
        low_stock = db.query(Products).filter(Products.Quantity <= Products.MinimumQuantity).all()

        result = [{'ProductID': p.ProductID, 'ProductName': p.ProductName, 'Quantity': float(p.Quantity)} for p in low_stock]
        return jsonify(result)
    finally:
        db.close()

@app.route('/low-stock')
@login_required
def low_stock_page():
    """View low stock items"""
    db = get_db()
    try:
        low_stock_items = db.query(Products).options(
            joinedload(Products.category)
        ).filter(Products.Quantity <= Products.MinimumQuantity).all()
        
        low_stock_data = []
        for item in low_stock_items:
            low_stock_data.append({
                'ProductID': item.ProductID,
                'ProductName': item.ProductName,
                'Quantity': item.Quantity,
                'MinimumQuantity': item.MinimumQuantity,
                'category': item.category.CategoryName if item.category else 'N/A',
                'category_id': item.CategoryID,
                'Description': item.Description,
                'Unit': item.unit.Units if item.unit else 'N/A',
                'ExpiryDate': item.ExpiryDate.strftime('%Y-%m-%d') if item.ExpiryDate else 'N/A'
            })
        
        return render_template('low_stock.html', low_stock_items=low_stock_data)
    finally:
        db.close()

@app.route('/expired-items')
@login_required
def expired_items_page():
    """View expired items page"""
    db = get_db()
    
    # Get search parameter
    search = request.args.get('search', '').strip()
    
    # Base query for expired items - EXCLUDE ARCHIVED ITEMS
    query = db.query(Products).options(
        joinedload(Products.category),
        joinedload(Products.brand),
        joinedload(Products.unit),
        joinedload(Products.supplier),
        joinedload(Products.hazard_class),
        joinedload(Products.storage_condition),
        joinedload(Products.storage_location),
        joinedload(Products.staff)
    ).filter(Products.ExpiryDate < datetime.now()).filter(Products.IsArchived == False)  # ADD THIS LINE
    
    # Apply search filter by item name only
    if search:
        query = query.filter(Products.ProductName.ilike(f'%{search}%'))
    
    expired_items = query.all()
    
    db.close()
    
    return render_template('expired_items.html', 
                         expired_items=expired_items,
                         now=datetime.now())

@app.route('/api/expired')
@login_required
def api_expired():
    """API endpoint for expired items"""
    db = get_db()
    expired = db.query(Products).filter(Products.ExpiryDate < datetime.now()).all()
    db.close()
    return jsonify([{'ProductID': p.ProductID, 'ProductName': p.ProductName, 'ExpiryDate': p.ExpiryDate.isoformat()} for p in expired])

CATEGORY_COLORS = [
    "#3498db", "#27ae60", "#f39c12", "#e74c3c",
    "#9b59b6", "#1abc9c", "#34495e", "#16a085"
]

# Delete (archive) expired items
@app.route('/api/delete-expired/<int:product_id>', methods=['POST'])
@login_required
def delete_expired(product_id):
    """Archive an expired item (soft delete)"""
    db = get_db()
    try:
        product = db.query(Products).filter(Products.ProductID == product_id).first()
        
        if not product:
            return jsonify({'success': False, 'message': 'Item not found'}), 404
        
        product.IsArchived = True
        db.commit()
        
        return jsonify({
            'success': True, 
            'message': f'Item "{product.ProductName}" has been archived.'
        })
    except Exception as e:
        db.rollback()
        return jsonify({'success': False, 'message': f'Error archiving item: {str(e)}'}), 500
    finally:
        db.close()

@app.route('/api/archive-training/<int:product_id>', methods=['POST'])
@login_required
def archive_training(product_id):
    """Move item to training use and archive it"""
    db = get_db()
    try:
        print(f"\n[DEBUG] Starting archive_training for product_id: {product_id}")
        
        product = db.query(Products).options(
            joinedload(Products.category),
            joinedload(Products.brand),
            joinedload(Products.unit),
            joinedload(Products.hazard_class)
        ).filter_by(ProductID=product_id).first()
        
        print(f"[DEBUG] Product found: {product}")
        
        if not product:
            print("[DEBUG] Product not found - returning 404")
            return jsonify({'success': False, 'message': 'Product not found'}), 404
        
        # Create training use record
        print(f"[DEBUG] Creating training use record...")
        training_record = TrainingUse(
            ProductID=product.ProductID,
            ProductName=product.ProductName,
            CategoryName=product.category.CategoryName if product.category else None,
            BrandName=product.brand.BrandNames if product.brand else None,
            LotNumber=product.LotNumber,
            BatchNumber=product.BatchNumber,
            ExpiryDate=product.ExpiryDate,
            Quantity=product.Quantity,
            Unit=product.unit.Units if product.unit else None,
            MarkedBy=session.get('username', 'System'),
            Notes=request.form.get('notes', 'Marked for training use from expired items')
        )
        
        print(f"[DEBUG] Training record created successfully")
        db.add(training_record)
        
        # Archive the product
        print(f"[DEBUG] Archiving product {product_id}")
        product.IsArchived = True
        product.ArchivedDate = datetime.utcnow()
        product.ArchivedReason = 'Training Use'
        
        print(f"[DEBUG] Committing to database...")
        db.commit()
        print(f"[DEBUG] Commit successful!")
        
        response = {
            'success': True, 
            'message': f'{product.ProductName} moved to training use and archived successfully!'
        }
        print(f"[DEBUG] Returning response: {response}")
        return jsonify(response)
    
    except Exception as e:
        print(f"\n[ERROR] Exception occurred in archive_training!")
        print(f"[ERROR] Exception type: {type(e).__name__}")
        print(f"[ERROR] Exception message: {str(e)}")
        import traceback
        traceback.print_exc()
        
        db.rollback()
        return jsonify({'success': False, 'message': f'Error: {str(e)}'}), 500
    finally:
        db.close()


@app.route('/api/archive-disposed/<int:product_id>', methods=['POST'])
@login_required
def archive_disposed(product_id):
    """Move item to disposed and archive it"""
    db = get_db()
    try:
        print(f"\n[DEBUG] Starting archive_disposed for product_id: {product_id}")
        
        product = db.query(Products).options(
            joinedload(Products.category),
            joinedload(Products.brand),
            joinedload(Products.unit),
            joinedload(Products.hazard_class)
        ).filter_by(ProductID=product_id).first()
        
        print(f"[DEBUG] Product found: {product}")
        
        if not product:
            print("[DEBUG] Product not found - returning 404")
            return jsonify({'success': False, 'message': 'Product not found'}), 404
        
        # Create disposed record
        print(f"[DEBUG] Creating disposed record...")
        disposed_record = DisposedItems(
            ProductID=product.ProductID,
            ProductName=product.ProductName,
            CategoryName=product.category.CategoryName if product.category else None,
            BrandName=product.brand.BrandNames if product.brand else None,
            LotNumber=product.LotNumber,
            BatchNumber=product.BatchNumber,
            ExpiryDate=product.ExpiryDate,
            Quantity=product.Quantity,
            Unit=product.unit.Units if product.unit else None,
            HazardClass=product.hazard_class.HazardClass if product.hazard_class else None,
            DisposedBy=session.get('username', 'System'),
            DisposalMethod=request.form.get('disposal_method', 'Standard disposal protocol'),
            Notes=request.form.get('notes', 'Disposed from expired items')
        )
        
        print(f"[DEBUG] Disposed record created successfully")
        db.add(disposed_record)
        
        # Archive the product
        print(f"[DEBUG] Archiving product {product_id}")
        product.IsArchived = True
        product.ArchivedDate = datetime.utcnow()
        product.ArchivedReason = 'Disposed'
        
        print(f"[DEBUG] Committing to database...")
        db.commit()
        print(f"[DEBUG] Commit successful!")
        
        response = {
            'success': True, 
            'message': f'{product.ProductName} marked as disposed and archived successfully!'
        }
        print(f"[DEBUG] Returning response: {response}")
        return jsonify(response)
    
    except Exception as e:
        print(f"\n[ERROR] Exception occurred in archive_disposed!")
        print(f"[ERROR] Exception type: {type(e).__name__}")
        print(f"[ERROR] Exception message: {str(e)}")
        import traceback
        traceback.print_exc()
        
        db.rollback()
        return jsonify({'success': False, 'message': f'Error: {str(e)}'}), 500
    finally:
        db.close()


@app.route('/training-use-report')
@login_required
def training_use_report():
    """View training use report"""
    db = get_db()
    
    training_items = db.query(TrainingUse).order_by(TrainingUse.DateMarked.desc()).all()
    
    db.close()
    
    return render_template('training_use_report.html', training_items=training_items)

@app.route('/disposed-report')
@login_required
def disposed_report():
    """View disposed items report"""
    db = get_db()
    
    disposed_items = db.query(DisposedItems).order_by(DisposedItems.DateDisposed.desc()).all()
    
    db.close()
    
    return render_template('disposed_report.html', disposed_items=disposed_items)


@app.route('/api/statistics')
@login_required
def api_statistics():
    """API endpoint for filtered statistics"""
    db = get_db()
    
    # Get filter parameters
    category_filter = request.args.get('category', '')
    date_range = request.args.get('date_range', '')
    
    # Base query for products
    products_query = db.query(Products).join(Categories)
    
    # Apply category filter
    if category_filter:
        products_query = products_query.filter(Categories.CategoryName == category_filter)
    
    # Apply date range filter
    if date_range:
        today = datetime.now()
        if date_range == 'today':
            start_date = today.replace(hour=0, minute=0, second=0, microsecond=0)
            products_query = products_query.filter(Products.DateAdded >= start_date)
        elif date_range == 'week':
            start_date = today - timedelta(days=7)
            products_query = products_query.filter(Products.DateAdded >= start_date)
        elif date_range == 'month':
            start_date = today - timedelta(days=30)
            products_query = products_query.filter(Products.DateAdded >= start_date)
        elif date_range == 'year':
            start_date = today - timedelta(days=365)
            products_query = products_query.filter(Products.DateAdded >= start_date)
    
    # Calculate total value
    total_value_result = products_query.with_entities(
        func.sum(Products.Quantity * Products.UnitPrice)
    ).scalar()
    total_value = float(total_value_result) if total_value_result else 0
    
    # Calculate total products
    total_products = products_query.count()
    
    # Get category distribution
    category_distribution_query = db.query(
        Categories.CategoryName,
        func.count(Products.ProductID)
    ).join(Products)
    
    if category_filter:
        category_distribution_query = category_distribution_query.filter(
            Categories.CategoryName == category_filter
        )
    
    if date_range:
        today = datetime.now()
        if date_range == 'today':
            start_date = today.replace(hour=0, minute=0, second=0, microsecond=0)
            category_distribution_query = category_distribution_query.filter(
                Products.DateAdded >= start_date
            )
        elif date_range == 'week':
            start_date = today - timedelta(days=7)
            category_distribution_query = category_distribution_query.filter(
                Products.DateAdded >= start_date
            )
        elif date_range == 'month':
            start_date = today - timedelta(days=30)
            category_distribution_query = category_distribution_query.filter(
                Products.DateAdded >= start_date
            )
        elif date_range == 'year':
            start_date = today - timedelta(days=365)
            category_distribution_query = category_distribution_query.filter(
                Products.DateAdded >= start_date
            )
    
    category_distribution = category_distribution_query.group_by(
        Categories.CategoryName
    ).all()
    
    total_categories = len(category_distribution)
    
    # Get top 5 products by total value
    top_5_query = db.query(
        Products.ProductName,
        Categories.CategoryName,
        Products.Quantity,
        Products.UnitPrice
    ).join(Categories)
    
    if category_filter:
        top_5_query = top_5_query.filter(Categories.CategoryName == category_filter)
    
    if date_range:
        today = datetime.now()
        if date_range == 'today':
            start_date = today.replace(hour=0, minute=0, second=0, microsecond=0)
            top_5_query = top_5_query.filter(Products.DateAdded >= start_date)
        elif date_range == 'week':
            start_date = today - timedelta(days=7)
            top_5_query = top_5_query.filter(Products.DateAdded >= start_date)
        elif date_range == 'month':
            start_date = today - timedelta(days=30)
            top_5_query = top_5_query.filter(Products.DateAdded >= start_date)
        elif date_range == 'year':
            start_date = today - timedelta(days=365)
            top_5_query = top_5_query.filter(Products.DateAdded >= start_date)
    
    top_5_products = top_5_query.all()
    
    # Sort by total value (quantity * unit price) and get top 5
    # Filter out products with None UnitPrice before sorting
    top_5_sorted = sorted(
        [p for p in top_5_products if p.UnitPrice is not None and p.Quantity is not None],
        key=lambda x: float(x.Quantity) * float(x.UnitPrice),
        reverse=True
    )[:5]
    
    # Format top 5 products for JSON response
    top_5_list = [
        {
            'name': product.ProductName,
            'category': product.CategoryName,
            'quantity': product.Quantity,
            'unit_price': float(product.UnitPrice) if product.UnitPrice else 0.0
        }
        for product in top_5_sorted
    ]
    
    # Format category distribution for JSON response
    category_dist_list = [
        {
            'category': category,
            'count': count
        }
        for category, count in category_distribution
    ]
    
    db.close()
    
    return jsonify({
        'total_value': total_value,
        'total_products': total_products,
        'total_categories': total_categories,
        'category_distribution': category_dist_list,
        'top_5_products': top_5_list
    })


@app.route('/reports')
@login_required
def reports():
    """Reports and analytics"""
    db = get_db()
    
    total_value_result = db.query(func.sum(Products.Quantity * Products.UnitPrice)).scalar()
    total_value = float(total_value_result) if total_value_result else 0
    
    inventory_by_category = db.query(
        Categories.CategoryName, 
        func.count(Products.ProductID)
    ).join(Products).group_by(Categories.CategoryName).all()
    
    db.close()
    
    return render_template('statistics.html',
                         total_value=total_value,
                         inventory_by_category=inventory_by_category,
                         category_colors=CATEGORY_COLORS,
                         now=datetime.now())


@app.route('/ai-help')
@login_required
def ai_help():
    """AI Help Assistant page"""
    return render_template('ai_help.html')


@app.route('/api/ai-help', methods=['POST'])
@login_required
def api_ai_help():
    """API endpoint for AI Help Assistant (to be implemented)"""
    try:
        data = request.get_json()
        user_message = data.get('message', '')
        
        if not user_message:
            return jsonify({'success': False, 'message': 'No message provided'}), 400
        
        ai_response = {
            'success': True,
            'message': f'AI Response: "{user_message}" - AI agent not yet configured'
        }
        
        return jsonify(ai_response)
    
    except Exception as e:
        return jsonify({'success': False, 'message': f'Error: {str(e)}'}), 500


# ================== AI Report Generator ====================

@app.route('/generate-report', methods=['GET', 'POST'])
@login_required  
def generate_report():
    """
    Handle both GET (show form) and POST (generate report) requests
    """
    if request.method == 'GET':
        db_session = SessionLocal()  
        try:
            staff_id = session.get('staff_id') or session.get('user_id')  
            
            # Get reports for current user, ordered by most recent
            reports = db_session.query(Reports).filter_by(
                StaffID=staff_id
            ).order_by(Reports.DateGenerated.desc()).all()
            
            return render_template('generate_report.html', reports=reports)
        finally:
            db_session.close()
    
    # POST request - handle report generation
    return generate_report_post()


@app.route('/check-new-reports')
@login_required
def check_new_reports():
    """
    Check for new reports that are ready for download
    Returns the count of reports with 'ready' status
    """
    db_session = SessionLocal()
    try:
        staff_id = session.get('staff_id') or session.get('user_id')
        
        # Count reports with 'ready' status
        ready_reports = db_session.query(Reports).filter_by(
            StaffID=staff_id,
            Status='ready'
        ).count()
        
        return jsonify({
            'success': True,
            'new_reports': ready_reports,
            'message': f'{ready_reports} report(s) ready'
        })
    
    except Exception as e:
        return jsonify({
            'success': False,
            'message': f'Error checking reports: {str(e)}'
        }), 500
    
    finally:
        db_session.close()


# ==================== Error Handlers ====================

@app.errorhandler(404)
def not_found(error):
    return render_template('404.html'), 404

@app.errorhandler(500)
def server_error(error):
    return render_template('500.html'), 500


if __name__ == '__main__':
    if not app.debug or os.environ.get("WERKZEUG_RUN_MAIN") == "true":
        seed_categories()
        seed_brands()
        seed_suppliers()
        seed_staff()
        seed_hazard_class()
        seed_storage_condition()
        seed_storage_location()
        seed_unit_of_measure()
        seed_admin() 
        # Automated alerts
        from apscheduler.schedulers.background import BackgroundScheduler
        from email_scheduler import run_all_scheduled_checks

        scheduler = BackgroundScheduler()

        scheduler.add_job(
            func=run_all_scheduled_checks,
            trigger='cron',
            hour=8,
            minute=30,
            id='email_alerts'
        )

        scheduler.start()

        import atexit
        atexit.register(lambda: scheduler.shutdown())

    app.run(debug=True, host='0.0.0.0', port=5001)