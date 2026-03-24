from sqlalchemy import create_engine, Column, Integer, String, Boolean, DateTime, ForeignKey, Text, Numeric, Date
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import relationship, sessionmaker
from datetime import datetime
from dotenv import load_dotenv
from werkzeug.security import generate_password_hash, check_password_hash
import os

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")

engine = create_engine(DATABASE_URL, echo=False)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

# ==================== Authentication Models ====================

class User(Base):
    """User authentication table"""
    __tablename__ = "Users"
    
    UserID = Column(Integer, primary_key=True, autoincrement=True)
    Username = Column(String(50), nullable=False, unique=True)  
    PasswordHash = Column(String(255), nullable=False)
    Role = Column(String(20), nullable=False)  
    StaffID = Column(Integer, ForeignKey("StaffInitials.StaffID"), nullable=True)  
    IsActive = Column(Boolean, default=True)
    CreatedDate = Column(DateTime, default=datetime.utcnow)
    LastLogin = Column(DateTime, nullable=True)
    CreatedBy = Column(Integer, ForeignKey("Users.UserID"), nullable=True)  
    
    # Relationships
    staff = relationship("StaffInitials", foreign_keys=[StaffID])
    created_by_user = relationship("User", remote_side=[UserID], foreign_keys=[CreatedBy])
    
    def set_password(self, password):
        """Hash and set password"""
        self.PasswordHash = generate_password_hash(password)
    
    def check_password(self, password):
        """Check if password matches"""
        return check_password_hash(self.PasswordHash, password)
    
    def __repr__(self):
        return f"<User(UserID={self.UserID}, Username='{self.Username}', Role='{self.Role}')>"


# ==================== Email Configuration Model ====================

class EmailConfiguration(Base):
    """Stores email configuration settings"""
    __tablename__ = 'EmailConfiguration'
    
    ConfigID = Column(Integer, primary_key=True, autoincrement=True)
    SMTPServer = Column(String(255), nullable=False)
    SMTPPort = Column(Integer, nullable=False, default=587)
    Encryption = Column(String(10), nullable=False, default='tls')  # tls, ssl, none
    EmailAddress = Column(String(255), nullable=False)
    EmailPassword = Column(String(255), nullable=False)  # Store encrypted in production
    FromName = Column(String(255), nullable=False, default='NFSL Inventory System')
    
    # Notification settings
    NotifyTransactions = Column(Boolean, default=True)
    NotifyLowStock = Column(Boolean, default=True)
    NotifyExpiry = Column(Boolean, default=True)
    RecipientEmails = Column(Text, nullable=False)  # Comma-separated emails
    
    # Metadata
    IsActive = Column(Boolean, default=True)
    CreatedAt = Column(DateTime, default=datetime.utcnow)
    UpdatedAt = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    UpdatedBy = Column(Integer, ForeignKey("Users.UserID"), nullable=True)
    
    def __repr__(self):
        return f'<EmailConfiguration(ConfigID={self.ConfigID}, EmailAddress="{self.EmailAddress}")>'
    
    def get_recipients_list(self):
        """Returns list of recipient emails"""
        return [email.strip() for email in self.RecipientEmails.split(',') if email.strip()]
    
    @staticmethod
    def get_active_config(session):
        """Get the active email configuration"""
        return session.query(EmailConfiguration).filter_by(IsActive=True).first()


# ==================== Existing Models ====================

class BrandNames(Base):
    __tablename__ = "BrandNames"
    
    BrandNameID = Column(Integer, primary_key=True, autoincrement=True)
    BrandNames = Column(String(255), nullable=False, unique=True)
    
    # Relationships
    products = relationship("Products", back_populates="brand")
    
    def __repr__(self):
        return f"<BrandNames(BrandNameID={self.BrandNameID}, BrandNames='{self.BrandNames}')>"


class Categories(Base):
    __tablename__ = "Catergories"
    
    CategoryID = Column(Integer, primary_key=True)
    CategoryName = Column(String(255), nullable=False)
    Description = Column(Text, nullable=True)
    
    # Relationships
    products = relationship("Products", back_populates="category")
    
    def __repr__(self):
        return f"<Categories(CategoryID={self.CategoryID}, CategoryName='{self.CategoryName}')>"


class HazardClass(Base):
    __tablename__ = "HazardClass"
    
    HazardClassID = Column(Integer, primary_key=True, autoincrement=True)
    HazardClass = Column(String(100), nullable=False, unique=True)
    
    # Relationships
    products = relationship("Products", back_populates="hazard_class")
    
    def __repr__(self):
        return f"<HazardClass(HazardClassID={self.HazardClassID}, HazardClass='{self.HazardClass}')>"


class StaffInitials(Base):
    __tablename__ = "StaffInitials"
    
    StaffID = Column(Integer, primary_key=True, autoincrement=True)
    StaffInitials = Column(String(10), nullable=False, unique=True)
    FullName = Column(String(255), nullable=False)
    
    # Relationships
    inventory_records = relationship("InventoryRecords", back_populates="staff")
    issuings = relationship("Issuing", back_populates="staff")
    transactions = relationship("Transactions", back_populates="staff")
    reports = relationship('Reports', back_populates='staff')
    
    def __repr__(self):
        return f"<StaffInitials(StaffID={self.StaffID}, StaffInitials='{self.StaffInitials}', FullName='{self.FullName}')>"


class StorageConditions(Base):
    __tablename__ = "StorageConditions"
    
    StorageConditionID = Column(Integer, primary_key=True, autoincrement=True)
    StorageConditions = Column(String(100), nullable=False, unique=True)
    
    # Relationships
    products = relationship("Products", back_populates="storage_condition")
    
    def __repr__(self):
        return f"<StorageConditions(StorageConditionID={self.StorageConditionID}, StorageConditions='{self.StorageConditions}')>"


class StorageLocation(Base):
    __tablename__ = "StorageLocation"
    
    StorageLocationID = Column(Integer, primary_key=True, autoincrement=True)
    StorageLocation = Column(String(255), nullable=False, unique=True)
    
    # Relationships
    products = relationship("Products", back_populates="storage_location")
    
    def __repr__(self):
        return f"<StorageLocation(StorageLocationID={self.StorageLocationID}, StorageLocation='{self.StorageLocation}')>"


class Suppliers(Base):
    __tablename__ = "Suppliers"
    
    SupplierID = Column(Integer, primary_key=True)
    SupplierName = Column(String(255), nullable=False)
    ContactPerson = Column(String(255), nullable=True)
    Phone = Column(String(20), nullable=True)
    Email = Column(String(255), nullable=True)
    Address = Column(Text, nullable=True)
    AccreditationStatus = Column(Boolean, default=False)
    AccreditationType = Column(String(100), nullable=True)
    ValidityOfAccreditation = Column(String(50), nullable=True)
    LicienceCertificate = Column(Boolean, default=False)
    Location = Column(String(255), nullable=True)
    RemarksNotes = Column(Text, nullable=True)
    
    # Relationships
    products = relationship("Products", back_populates="supplier")
    
    def __repr__(self):
        return f"<Suppliers(SupplierID={self.SupplierID}, SupplierName='{self.SupplierName}')>"


class UnitofMeasure(Base):
    __tablename__ = "Units"
    
    UnitID = Column(Integer, primary_key=True, autoincrement=True)
    Units = Column(String(50), nullable=False, unique=True)
    
    # Relationships
    products = relationship("Products", back_populates="unit")
    
    def __repr__(self):
        return f"<Units(UnitID={self.UnitID}, Units='{self.Units}')>"


class Products(Base):
    __tablename__ = "Products"
    
    ProductID = Column(Integer, primary_key=True, autoincrement=True)
    ProductName = Column(String(255), nullable=False)
    CategoryID = Column(Integer, ForeignKey("Catergories.CategoryID"), nullable=False)
    BrandNameID = Column(Integer, ForeignKey("BrandNames.BrandNameID"), nullable=True)
    SupplierID = Column(Integer, ForeignKey("Suppliers.SupplierID"), nullable=True)
    UnitID = Column(Integer, ForeignKey("Units.UnitID"), nullable=True)
    HazardClassID = Column(Integer, ForeignKey("HazardClass.HazardClassID"), nullable=True)
    StorageConditionID = Column(Integer, ForeignKey("StorageConditions.StorageConditionID"), nullable=True)
    StorageLocationID = Column(Integer, ForeignKey("StorageLocation.StorageLocationID"), nullable=True)
    LotNumber = Column(String(255), nullable=True)
    BatchNumber = Column(String(255), nullable=True)
    QuantityReceived = Column(Numeric(10), default=0)
    Quantity = Column(Numeric(10, 2), default=0)
    QuantityperUnit = Column(String(50), nullable=True)
    MinimumQuantity = Column(Numeric(10, 2), nullable=True)
    UnitPrice = Column(Numeric(10, 2), nullable=True)
    TotalCost = Column(Numeric(15, 2), nullable=True)
    ExpiryDate = Column(DateTime, nullable=True)
    DateReceived = Column(DateTime, nullable=True)
    DateAdded = Column(DateTime, default=datetime.utcnow)
    StaffID = Column(Integer, ForeignKey("StaffInitials.StaffID"), nullable=True)
    Description = Column(Text, nullable=True)
    
    # NEW FIELDS
    InspectionDone = Column(String(10), nullable=True)  # 'Yes' or 'No'
    SourceOfItem = Column(String(50), nullable=True)    # 'Donated' or 'Purchased'
    DonorName = Column(String(255), nullable=True)      # Name of donor if donated
    PurchasedBy = Column(String(255), nullable=True)    # Name of purchaser if purchased
    
    # Archive columns for tracking archived/disposed items
    IsArchived = Column(Boolean, default=False)
    ArchivedDate = Column(DateTime, nullable=True)
    ArchivedReason = Column(String(100), nullable=True)
    
    # Relationships
    category = relationship("Categories", back_populates="products")
    brand = relationship("BrandNames", back_populates="products")
    supplier = relationship("Suppliers", back_populates="products")
    unit = relationship("UnitofMeasure", back_populates="products")
    hazard_class = relationship("HazardClass", back_populates="products")
    storage_condition = relationship("StorageConditions", back_populates="products")
    storage_location = relationship("StorageLocation", back_populates="products")
    staff = relationship("StaffInitials")
    inventory_records = relationship("InventoryRecords", back_populates="product")
    issuings = relationship("Issuing", back_populates="product")
    transactions = relationship("Transactions", back_populates="product")
    
    def __repr__(self):
        return f"<Products(ProductID={self.ProductID}, ProductName='{self.ProductName}')>"


class Issuing(Base):
    __tablename__ = "Issuing"
    
    IssuingID = Column(Integer, primary_key=True, autoincrement=True)
    ProductID = Column(Integer, ForeignKey("Products.ProductID"), nullable=False)
    ItemName = Column(String(255), nullable=False)
    Category = Column(String(255), nullable=True)
    Brand = Column(String(255), nullable=True)
    QuantityIssued = Column(Numeric(10, 2), nullable=False)
    StaffID = Column(Integer, ForeignKey("StaffInitials.StaffID"), nullable=False)
    IssuedBy = Column(String(10), nullable=False)
    Purpose = Column(Text, nullable=False)
    IssuingDate = Column(DateTime, default=datetime.utcnow, nullable=False)
    
    # Relationships
    product = relationship("Products", back_populates="issuings")
    staff = relationship("StaffInitials", back_populates="issuings")
    
    def __repr__(self):
        return f"<Issuing(IssuingID={self.IssuingID}, ItemName='{self.ItemName}', QuantityIssued={self.QuantityIssued})>"


class Transactions(Base):
    __tablename__ = "Transactions"
    
    TransactionID = Column(Integer, primary_key=True, autoincrement=True)
    TransactionType = Column(String(50), nullable=False)
    TransactionDate = Column(DateTime, default=datetime.utcnow, nullable=False)
    ProductID = Column(Integer, ForeignKey("Products.ProductID"), nullable=False)
    ProductName = Column(String(255), nullable=False)
    BrandName = Column(String(255), nullable=True)
    LotNumber = Column(String(255), nullable=True)
    BatchNumber = Column(String(255), nullable=True)
    ExpiryDate = Column(DateTime, nullable=True)
    QuantityChange = Column(Numeric(10, 2), nullable=False)
    StorageLocation = Column(String(255), nullable=True)
    StaffID = Column(Integer, ForeignKey("StaffInitials.StaffID"), nullable=False)
    StaffInitials = Column(String(10), nullable=False)
    Purpose = Column(Text, nullable=True)
    Notes = Column(Text, nullable=True)
    
    # Relationships
    product = relationship("Products", back_populates="transactions")
    staff = relationship("StaffInitials", back_populates="transactions")
    
    def __repr__(self):
        return f"<Transactions(TransactionID={self.TransactionID}, Type='{self.TransactionType}', Product='{self.ProductName}')>"


class TrainingUse(Base):
    __tablename__ = "TrainingUse"
    
    TrainingUseID = Column(Integer, primary_key=True, autoincrement=True)
    ProductID = Column(Integer, ForeignKey("Products.ProductID"), nullable=False)
    ProductName = Column(String(255), nullable=False)
    CategoryName = Column(String(255), nullable=True)
    BrandName = Column(String(255), nullable=True)
    LotNumber = Column(String(255), nullable=True)
    BatchNumber = Column(String(255), nullable=True)
    ExpiryDate = Column(DateTime, nullable=True)
    Quantity = Column(Numeric(10, 2), nullable=False)
    Unit = Column(String(50), nullable=True)
    DateMarked = Column(DateTime, default=datetime.utcnow, nullable=False)
    MarkedBy = Column(String(255), nullable=True)
    Notes = Column(Text, nullable=True)
    
    # Relationships
    product = relationship("Products")
    
    def __repr__(self):
        return f"<TrainingUse(TrainingUseID={self.TrainingUseID}, ProductName='{self.ProductName}', Quantity={self.Quantity})>"


class DisposedItems(Base):
    __tablename__ = "DisposedItems"
    
    DisposedID = Column(Integer, primary_key=True, autoincrement=True)
    ProductID = Column(Integer, ForeignKey("Products.ProductID"), nullable=False)
    ProductName = Column(String(255), nullable=False)
    CategoryName = Column(String(255), nullable=True)
    BrandName = Column(String(255), nullable=True)
    LotNumber = Column(String(255), nullable=True)
    BatchNumber = Column(String(255), nullable=True)
    ExpiryDate = Column(DateTime, nullable=True)
    Quantity = Column(Numeric(10, 2), nullable=False)
    Unit = Column(String(50), nullable=True)
    HazardClass = Column(String(100), nullable=True)
    DateDisposed = Column(DateTime, default=datetime.utcnow, nullable=False)
    DisposedBy = Column(String(255), nullable=True)
    DisposalMethod = Column(String(255), nullable=True)
    Notes = Column(Text, nullable=True)
    
    # Relationships
    product = relationship("Products")
    
    def __repr__(self):
        return f"<DisposedItems(DisposedID={self.DisposedID}, ProductName='{self.ProductName}', Quantity={self.Quantity})>"


class InventoryRecords(Base):
    __tablename__ = "InventoryRecords"
    
    RecordID = Column(Integer, primary_key=True, autoincrement=True)
    ProductID = Column(Integer, ForeignKey("Products.ProductID"), nullable=False)
    StaffID = Column(Integer, ForeignKey("StaffInitials.StaffID"), nullable=False)
    TransactionType = Column(String(50), nullable=False)
    Quantity = Column(Numeric(10, 2), nullable=False)
    TransactionDate = Column(DateTime, default=datetime.utcnow)
    Notes = Column(Text, nullable=True)
    
    # Relationships
    product = relationship("Products", back_populates="inventory_records")
    staff = relationship("StaffInitials", back_populates="inventory_records")
    
    def __repr__(self):
        return f"<InventoryRecords(RecordID={self.RecordID}, ProductID={self.ProductID}, TransactionType='{self.TransactionType}')>"
    
class Reports(Base):
    """Model for tracking generated reports"""
    __tablename__ = 'Reports'
    
    ReportID = Column(Integer, primary_key=True, autoincrement=True)
    ReportName = Column(String(255), nullable=False)
    ReportType = Column(String(50), nullable=False)  # monthly, quarterly, yearly, custom
    DateGenerated = Column(DateTime, nullable=False, default=datetime.utcnow)
    Status = Column(String(20), nullable=False, default='generating')  # generating, ready, error, downloaded
    FilePath = Column(String(500), nullable=True)
    ErrorMessage = Column(Text, nullable=True)
    Downloaded = Column(Boolean, default=False)
    DownloadDate = Column(DateTime, nullable=True)
    StaffID = Column(Integer, ForeignKey('StaffInitials.StaffID'), nullable=False)
    
    # Report parameters
    StartDate = Column(Date, nullable=True)
    EndDate = Column(Date, nullable=True)
    IncludeTransactions = Column(Boolean, default=True)
    IncludeLowStock = Column(Boolean, default=True)
    IncludeExpired = Column(Boolean, default=True)
    IncludeInventory = Column(Boolean, default=False)
    IncludeSuppliers = Column(Boolean, default=False)
    IncludeFinancial = Column(Boolean, default=False)
    
    # Relationships
    staff = relationship('StaffInitials', back_populates='reports')
    
    def __repr__(self):
        return f'<Reports(ReportID={self.ReportID}, ReportName="{self.ReportName}", Status="{self.Status}")>'
    
    def to_dict(self):
        """Convert report to dictionary for JSON serialization"""
        return {
            'id': self.ReportID,
            'name': self.ReportName,
            'type': self.ReportType,
            'date_generated': self.DateGenerated.strftime('%Y-%m-%d %H:%M:%S'),
            'status': self.Status,
            'downloaded': self.Downloaded,
            'download_date': self.DownloadDate.strftime('%Y-%m-%d %H:%M:%S') if self.DownloadDate else None
        }

# ==================== Helper Functions ====================

def init_db():
    """Create all database tables"""
    Base.metadata.create_all(bind=engine)
    print("Database tables created successfully!")


def get_db_session():
    """Get a database session"""
    return SessionLocal()


def close_db_session(session):
    """Close a database session"""
    session.close()


if __name__ == "__main__":
    init_db()
    print("Database initialized!")