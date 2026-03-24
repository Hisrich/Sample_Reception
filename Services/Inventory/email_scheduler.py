from datetime import datetime, timedelta
from models import Products, Transactions, get_db_session, close_db_session
from main import send_low_stock_alert, send_expiry_alert
import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def check_and_send_low_stock_alerts():

    session = get_db_session()
    
    try:
        # Get current low stock items
        current_low_stock = session.query(Products).filter(
            Products.Quantity < Products.MinimumQuantity,
            Products.MinimumQuantity.isnot(None),
            Products.IsArchived == False
        ).all()
        
        low_stock_items = []
        
        # Add currently low stock items
        for product in current_low_stock:
            deficit = float(product.MinimumQuantity - product.Quantity)
            low_stock_items.append({
                'product_name': product.ProductName,
                'current_quantity': float(product.Quantity),
                'minimum_quantity': float(product.MinimumQuantity),
                'deficit': deficit,
                'status': 'Currently Low'
            })
        
        # Calculate projected low stock (items that will be low in 30 days)
        thirty_days_ago = datetime.now() - timedelta(days=30)
        
        # Get all active products with minimum quantity set
        active_products = session.query(Products).filter(
            Products.MinimumQuantity.isnot(None),
            Products.IsArchived == False,
            Products.Quantity >= Products.MinimumQuantity  # Currently adequate
        ).all()
        
        for product in active_products:
            # Calculate usage rate from last 30 days
            recent_issuings = session.query(Transactions).filter(
                Transactions.ProductID == product.ProductID,
                Transactions.TransactionType == 'Issuing',
                Transactions.TransactionDate >= thirty_days_ago
            ).all()
            
            if recent_issuings:
                total_issued = sum(float(t.QuantityChange) for t in recent_issuings)
                daily_usage = total_issued / 30
                projected_quantity = float(product.Quantity) - (daily_usage * 30)
                
                # If projected to be low stock in 30 days
                if projected_quantity < float(product.MinimumQuantity):
                    deficit = float(product.MinimumQuantity) - projected_quantity
                    low_stock_items.append({
                        'product_name': product.ProductName,
                        'current_quantity': float(product.Quantity),
                        'minimum_quantity': float(product.MinimumQuantity),
                        'deficit': deficit,
                        'status': 'Projected Low in 30 days'
                    })
        
        if not low_stock_items:
            logger.info("No low stock items found (current or projected)")
            return
        
        logger.info(f"Found {len(low_stock_items)} low stock items (current + projected)")
        
        # Send email alert
        success = send_low_stock_alert(low_stock_items)
        
        if success:
            logger.info("Low stock alert email sent successfully")
        else:
            logger.warning("Failed to send low stock alert email")
            
    except Exception as e:
        logger.error(f"Error checking low stock: {str(e)}")
        import traceback
        logger.error(traceback.format_exc())
        
    finally:
        close_db_session(session)


def check_and_send_expiry_alerts():

    session = get_db_session()
    
    try:
        now = datetime.now()
        thirty_days_from_now = now + timedelta(days=30)
        
        # Query for items already expired OR expiring within 30 days
        expiring_products = session.query(Products).filter(
            Products.ExpiryDate.isnot(None),
            Products.ExpiryDate <= thirty_days_from_now,  
            Products.IsArchived == False,
            Products.Quantity > 0
        ).all()
        
        if not expiring_products:
            logger.info("No expired or expiring items found")
            return
        
        # Prepare data for email
        expiring_items = []
        for product in expiring_products:
            days_until_expiry = (product.ExpiryDate - now).days
            
            # Determine status
            if days_until_expiry < 0:
                status = f"EXPIRED {abs(days_until_expiry)} days ago"
                urgency = "expired"
            elif days_until_expiry == 0:
                status = "EXPIRES TODAY"
                urgency = "today"
            elif days_until_expiry <= 7:
                status = f"Expires in {days_until_expiry} days"
                urgency = "critical"
            elif days_until_expiry <= 14:
                status = f"Expires in {days_until_expiry} days"
                urgency = "high"
            else:
                status = f"Expires in {days_until_expiry} days"
                urgency = "medium"
            
            expiring_items.append({
                'product_name': product.ProductName,
                'batch_number': product.BatchNumber or product.LotNumber or 'N/A',
                'quantity': float(product.Quantity),
                'expiry_date': product.ExpiryDate,
                'days_until_expiry': days_until_expiry,
                'status': status,
                'urgency': urgency
            })
        
        # Sort by urgency: expired first, then by days until expiry
        expiring_items.sort(key=lambda x: (x['urgency'] != 'expired', x['days_until_expiry']))
        
        logger.info(f"Found {len(expiring_items)} expired or expiring items")
        
        # Send email alert
        success = send_expiry_alert(expiring_items)
        
        if success:
            logger.info("Expiry alert email sent successfully")
        else:
            logger.warning("Failed to send expiry alert email")
            
    except Exception as e:
        logger.error(f"Error checking expiring items: {str(e)}")
        import traceback
        logger.error(traceback.format_exc())
        
    finally:
        close_db_session(session)


def run_all_scheduled_checks():
    logger.info("=" * 60)
    logger.info("Running scheduled email checks at 8:00 AM...")
    logger.info("=" * 60)
    
    check_and_send_low_stock_alerts()
    check_and_send_expiry_alerts()
    
    logger.info("=" * 60)
    logger.info("Scheduled email checks completed")
    logger.info("=" * 60)


# Example 4: Manual testing
if __name__ == "__main__":
    logger.info("Running manual email alert checks...")
    run_all_scheduled_checks()