import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from datetime import datetime, timedelta
import logging
from typing import Optional, List, Dict
import traceback

logger = logging.getLogger(__name__)


class EmailService:
    """Service for sending email notifications"""
    
    def __init__(self, config):
        """
        Initialize email service with configuration
        
        Args:
            config: EmailConfiguration model instance
        """
        self.config = config
    
    def _create_smtp_connection(self):
        """Create and return SMTP connection"""
        try:
            if self.config.Encryption == 'ssl':
                smtp = smtplib.SMTP_SSL(self.config.SMTPServer, self.config.SMTPPort, timeout=30)
            else:
                smtp = smtplib.SMTP(self.config.SMTPServer, self.config.SMTPPort, timeout=30)
                if self.config.Encryption == 'tls':
                    smtp.starttls()
            
            smtp.login(self.config.EmailAddress, self.config.EmailPassword)
            logger.info(f"SMTP connection established to {self.config.SMTPServer}")
            return smtp
        except smtplib.SMTPAuthenticationError:
            logger.error("SMTP Authentication failed. Check email and password.")
            raise Exception("Email authentication failed. Please check your credentials.")
        except smtplib.SMTPException as e:
            logger.error(f"SMTP error: {str(e)}")
            raise Exception(f"SMTP error: {str(e)}")
        except Exception as e:
            logger.error(f"Failed to create SMTP connection: {str(e)}")
            raise Exception(f"Connection failed: {str(e)}")
    
    def send_email(self, subject: str, html_content: str, text_content: Optional[str] = None) -> bool:
        """
        Send email to configured recipients
        
        Args:
            subject: Email subject
            html_content: HTML body content
            text_content: Plain text alternative (optional)
        
        Returns:
            bool: True if sent successfully, False otherwise
        """
        try:
            msg = MIMEMultipart('alternative')
            msg['From'] = f"{self.config.FromName} <{self.config.EmailAddress}>"
            msg['To'] = self.config.RecipientEmails
            msg['Subject'] = subject
            msg['Date'] = datetime.utcnow().strftime('%a, %d %b %Y %H:%M:%S +0000')
            
            # Add plain text version
            if text_content:
                part1 = MIMEText(text_content, 'plain')
                msg.attach(part1)
            
            # Add HTML version
            part2 = MIMEText(html_content, 'html')
            msg.attach(part2)
            
            # Send email
            smtp = self._create_smtp_connection()
            recipients = self.config.get_recipients_list()
            smtp.sendmail(self.config.EmailAddress, recipients, msg.as_string())
            smtp.quit()
            
            logger.info(f"Email sent successfully: {subject}")
            return True
            
        except Exception as e:
            logger.error(f"Failed to send email: {str(e)}\n{traceback.format_exc()}")
            return False
    
    def send_test_email(self) -> Dict[str, any]:
        """Send a test email to verify configuration"""
        subject = "Test Email - NFSL Inventory System"
        
        html_content = f"""
        <!DOCTYPE html>
        <html>
        <head>
            <style>
                body {{ font-family: Arial, sans-serif; line-height: 1.6; color: #333; }}
                .container {{ max-width: 600px; margin: 0 auto; padding: 20px; }}
                .header {{ background-color: #007bff; color: white; padding: 20px; text-align: center; border-radius: 5px 5px 0 0; }}
                .content {{ background-color: #f8f9fa; padding: 20px; border: 1px solid #dee2e6; }}
                .footer {{ background-color: #e9ecef; padding: 15px; text-align: center; font-size: 12px; color: #6c757d; border-radius: 0 0 5px 5px; }}
                .success-badge {{ background-color: #28a745; color: white; padding: 10px 20px; border-radius: 5px; display: inline-block; margin: 10px 0; }}
            </style>
        </head>
        <body>
            <div class="container">
                <div class="header">
                    <h2>✓ Email Configuration Test</h2>
                </div>
                <div class="content">
                    <div class="success-badge">✓ Configuration Successful</div>
                    <p>Hello,</p>
                    <p>This is a test email from the NFSL Inventory System. If you're reading this, your email configuration is working correctly!</p>
                    
                    <h3>Configuration Details:</h3>
                    <ul>
                        <li><strong>SMTP Server:</strong> {self.config.SMTPServer}:{self.config.SMTPPort}</li>
                        <li><strong>Encryption:</strong> {self.config.Encryption.upper()}</li>
                        <li><strong>From:</strong> {self.config.FromName} &lt;{self.config.EmailAddress}&gt;</li>
                        <li><strong>Test Time:</strong> {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</li>
                    </ul>
                    
                    <p>Your system is now ready to send notifications for:</p>
                    <ul>
                        <li>{'✓' if self.config.NotifyTransactions else '✗'} Transaction alerts (every receive/issue)</li>
                        <li>{'✓' if self.config.NotifyLowStock else '✗'} Low stock warnings (current + projected)</li>
                        <li>{'✓' if self.config.NotifyExpiry else '✗'} Expiry reminders (expired + expiring soon)</li>
                    </ul>
                </div>
                <div class="footer">
                    <p>NFSL Inventory Management System<br>
                    This is an automated message. Please do not reply.</p>
                </div>
            </div>
        </body>
        </html>
        """
        
        success = self.send_email(subject, html_content)
        
        if success:
            return {'success': True, 'message': 'Test email sent successfully! Check your inbox.'}
        else:
            return {'success': False, 'message': 'Failed to send test email. Please check your configuration.'}
    
    def send_transaction_notification(self, transaction_data: Dict) -> bool:
        """Send notification for a new transaction"""
        if not self.config.NotifyTransactions:
            return False
        
        transaction_type = transaction_data.get('type', 'Unknown')
        subject = f"📦 New Transaction - {transaction_type}"
        
        # Determine icon and color based on transaction type
        if 'receiv' in transaction_type.lower():
            icon = "📥"
            color = "#28a745"  # Green
            action = "received into"
        else:
            icon = "📤"
            color = "#007bff"  # Blue
            action = "issued from"
        
        html_content = f"""
        <!DOCTYPE html>
        <html>
        <head>
            <style>
                body {{ font-family: Arial, sans-serif; line-height: 1.6; color: #333; }}
                .container {{ max-width: 600px; margin: 0 auto; padding: 20px; }}
                .header {{ background-color: {color}; color: white; padding: 20px; text-align: center; border-radius: 5px 5px 0 0; }}
                .content {{ background-color: #ffffff; padding: 20px; border: 1px solid #dee2e6; }}
                .transaction-details {{ background-color: #f8f9fa; padding: 15px; border-left: 4px solid {color}; margin: 15px 0; }}
                .detail-row {{ margin: 8px 0; }}
                .label {{ font-weight: bold; color: #495057; }}
                .value {{ color: #212529; }}
                .footer {{ background-color: #e9ecef; padding: 15px; text-align: center; font-size: 12px; color: #6c757d; border-radius: 0 0 5px 5px; }}
            </style>
        </head>
        <body>
            <div class="container">
                <div class="header">
                    <h2>{icon} New Transaction Recorded</h2>
                </div>
                <div class="content">
                    <p>Hello,</p>
                    <p>A new transaction has been {action} the NFSL Inventory System:</p>
                    
                    <div class="transaction-details">
                        <div class="detail-row">
                            <span class="label">Transaction Type:</span>
                            <span class="value">{transaction_data.get('type', 'N/A')}</span>
                        </div>
                        <div class="detail-row">
                            <span class="label">Product Name:</span>
                            <span class="value">{transaction_data.get('product_name', 'N/A')}</span>
                        </div>
                        <div class="detail-row">
                            <span class="label">Brand:</span>
                            <span class="value">{transaction_data.get('brand', 'N/A')}</span>
                        </div>
                        <div class="detail-row">
                            <span class="label">Quantity:</span>
                            <span class="value">{transaction_data.get('quantity', 'N/A')} units</span>
                        </div>
                        <div class="detail-row">
                            <span class="label">Staff:</span>
                            <span class="value">{transaction_data.get('staff', 'N/A')}</span>
                        </div>
                        <div class="detail-row">
                            <span class="label">Date & Time:</span>
                            <span class="value">{transaction_data.get('date', datetime.now()).strftime('%Y-%m-%d %H:%M:%S') if isinstance(transaction_data.get('date'), datetime) else transaction_data.get('date', 'N/A')}</span>
                        </div>
                        {f'<div class="detail-row"><span class="label">Purpose:</span><span class="value">{transaction_data.get("purpose", "N/A")}</span></div>' if transaction_data.get('purpose') else ''}
                        {f'<div class="detail-row"><span class="label">Notes:</span><span class="value">{transaction_data.get("notes", "N/A")}</span></div>' if transaction_data.get('notes') else ''}
                    </div>
                    
                    <p><small>Please log in to the inventory system to view complete details and update records as needed.</small></p>
                </div>
                <div class="footer">
                    <p>NFSL Inventory Management System<br>
                    Automated notification - Generated at {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</p>
                </div>
            </div>
        </body>
        </html>
        """
        
        return self.send_email(subject, html_content)
    
    def send_low_stock_alert(self, low_stock_items: List[Dict]) -> bool:
        """Send alert for low stock items (current + projected)"""
        if not self.config.NotifyLowStock or not low_stock_items:
            return False
        
        # Separate current and projected
        current_low = [item for item in low_stock_items if item.get('status') == 'Currently Low']
        projected_low = [item for item in low_stock_items if 'Projected' in item.get('status', '')]
        
        subject = f"⚠️ Low Stock Alert - {len(low_stock_items)} Item(s) Require Attention"
        
        items_html = ""
        for item in low_stock_items:
            status_color = "#dc3545" if item.get('status') == 'Currently Low' else "#ffc107"
            items_html += f"""
            <tr>
                <td style="padding: 10px; border-bottom: 1px solid #dee2e6;">{item.get('product_name', 'N/A')}</td>
                <td style="padding: 10px; border-bottom: 1px solid #dee2e6; text-align: center;">{item.get('current_quantity', 0)}</td>
                <td style="padding: 10px; border-bottom: 1px solid #dee2e6; text-align: center;">{item.get('minimum_quantity', 0)}</td>
                <td style="padding: 10px; border-bottom: 1px solid #dee2e6; text-align: center; color: #dc3545; font-weight: bold;">
                    {item.get('deficit', 0):.2f}
                </td>
                <td style="padding: 10px; border-bottom: 1px solid #dee2e6; text-align: center;">
                    <span style="background-color: {status_color}; color: white; padding: 3px 8px; border-radius: 3px; font-size: 11px;">
                        {item.get('status', 'N/A')}
                    </span>
                </td>
            </tr>
            """
        
        html_content = f"""
        <!DOCTYPE html>
        <html>
        <head>
            <style>
                body {{ font-family: Arial, sans-serif; line-height: 1.6; color: #333; }}
                .container {{ max-width: 750px; margin: 0 auto; padding: 20px; }}
                .header {{ background-color: #ffc107; color: #000; padding: 20px; text-align: center; border-radius: 5px 5px 0 0; }}
                .content {{ background-color: #ffffff; padding: 20px; border: 1px solid #dee2e6; }}
                .alert-box {{ background-color: #fff3cd; border-left: 4px solid #ffc107; padding: 15px; margin: 15px 0; }}
                table {{ width: 100%; border-collapse: collapse; margin: 15px 0; }}
                th {{ background-color: #f8f9fa; padding: 12px; text-align: left; border-bottom: 2px solid #dee2e6; font-size: 13px; }}
                .footer {{ background-color: #e9ecef; padding: 15px; text-align: center; font-size: 12px; color: #6c757d; border-radius: 0 0 5px 5px; }}
                .summary-box {{ background-color: #f8f9fa; padding: 15px; margin: 15px 0; border-radius: 5px; }}
            </style>
        </head>
        <body>
            <div class="container">
                <div class="header">
                    <h2>⚠️ Low Stock Alert - Daily Report</h2>
                </div>
                <div class="content">
                    <div class="alert-box">
                        <strong>⚠️ Warning:</strong> {len(low_stock_items)} item(s) require immediate attention.
                    </div>
                    
                    <div class="summary-box">
                        <strong>Summary:</strong><br>
                        • <strong style="color: #dc3545;">{len(current_low)}</strong> items currently below minimum stock<br>
                        • <strong style="color: #ffc107;">{len(projected_low)}</strong> items projected to be low in 30 days
                    </div>
                    
                    <p><strong>Items requiring attention:</strong></p>
                    
                    <table>
                        <thead>
                            <tr>
                                <th>Product Name</th>
                                <th style="text-align: center;">Current Stock</th>
                                <th style="text-align: center;">Minimum Required</th>
                                <th style="text-align: center;">Deficit</th>
                                <th style="text-align: center;">Status</th>
                            </tr>
                        </thead>
                        <tbody>
                            {items_html}
                        </tbody>
                    </table>
                    
                    <div class="alert-box">
                        <strong>📋 Recommended Actions:</strong>
                        <ul style="margin: 10px 0;">
                            <li>Review and initiate purchase orders for critically low items</li>
                            <li>Contact suppliers for items marked "Currently Low"</li>
                            <li>Plan ahead for items projected to be low in 30 days</li>
                            <li>Update minimum quantity thresholds if necessary</li>
                        </ul>
                    </div>
                    
                    <p><small>Report generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</small></p>
                </div>
                <div class="footer">
                    <p>NFSL Inventory Management System - Daily Automated Alert<br>
                    This email was sent to: {self.config.RecipientEmails}</p>
                </div>
            </div>
        </body>
        </html>
        """
        
        return self.send_email(subject, html_content)
    
    def send_expiry_alert(self, expiring_items: List[Dict]) -> bool:
        """Send alert for expired and expiring items"""
        if not self.config.NotifyExpiry or not expiring_items:
            return False
        
        # Separate expired and expiring
        expired_items = [item for item in expiring_items if item.get('days_until_expiry', 0) < 0]
        expiring_soon = [item for item in expiring_items if item.get('days_until_expiry', 0) >= 0]
        
        subject = f"📅 Expiry Alert - {len(expired_items)} Expired, {len(expiring_soon)} Expiring Soon"
        
        items_html = ""
        for item in expiring_items:
            expiry_date = item.get('expiry_date')
            if isinstance(expiry_date, str):
                expiry_display = expiry_date
            else:
                expiry_display = expiry_date.strftime('%Y-%m-%d') if expiry_date else 'N/A'
            
            days_until = item.get('days_until_expiry', 0)
            
            # Color coding based on urgency
            if days_until < 0:
                urgency_color = '#dc3545'  # Red - Expired
            elif days_until == 0:
                urgency_color = '#dc3545'  # Red - Expires today
            elif days_until <= 7:
                urgency_color = '#dc3545'  # Red - Critical
            elif days_until <= 14:
                urgency_color = '#ffc107'  # Yellow - High
            else:
                urgency_color = '#fd7e14'  # Orange - Medium
            
            items_html += f"""
            <tr>
                <td style="padding: 10px; border-bottom: 1px solid #dee2e6;">{item.get('product_name', 'N/A')}</td>
                <td style="padding: 10px; border-bottom: 1px solid #dee2e6; text-align: center;">{item.get('batch_number', 'N/A')}</td>
                <td style="padding: 10px; border-bottom: 1px solid #dee2e6; text-align: center;">{item.get('quantity', 0)}</td>
                <td style="padding: 10px; border-bottom: 1px solid #dee2e6; text-align: center;">{expiry_display}</td>
                <td style="padding: 10px; border-bottom: 1px solid #dee2e6; text-align: center;">
                    <span style="background-color: {urgency_color}; color: white; padding: 3px 8px; border-radius: 3px; font-size: 11px; font-weight: bold;">
                        {item.get('status', 'N/A')}
                    </span>
                </td>
            </tr>
            """
        
        html_content = f"""
        <!DOCTYPE html>
        <html>
        <head>
            <style>
                body {{ font-family: Arial, sans-serif; line-height: 1.6; color: #333; }}
                .container {{ max-width: 750px; margin: 0 auto; padding: 20px; }}
                .header {{ background-color: #fd7e14; color: white; padding: 20px; text-align: center; border-radius: 5px 5px 0 0; }}
                .content {{ background-color: #ffffff; padding: 20px; border: 1px solid #dee2e6; }}
                .alert-box {{ background-color: #fff3cd; border-left: 4px solid #fd7e14; padding: 15px; margin: 15px 0; }}
                .critical-box {{ background-color: #f8d7da; border-left: 4px solid #dc3545; padding: 15px; margin: 15px 0; }}
                table {{ width: 100%; border-collapse: collapse; margin: 15px 0; }}
                th {{ background-color: #f8f9fa; padding: 12px; text-align: left; border-bottom: 2px solid #dee2e6; font-size: 13px; }}
                .footer {{ background-color: #e9ecef; padding: 15px; text-align: center; font-size: 12px; color: #6c757d; border-radius: 0 0 5px 5px; }}
                .legend {{ background-color: #f8f9fa; padding: 10px; margin: 15px 0; font-size: 12px; }}
                .summary-box {{ background-color: #f8f9fa; padding: 15px; margin: 15px 0; border-radius: 5px; }}
            </style>
        </head>
        <body>
            <div class="container">
                <div class="header">
                    <h2>📅 Expiry Alert - Daily Report</h2>
                </div>
                <div class="content">
                    {f'<div class="critical-box"><strong>🚨 CRITICAL:</strong> {len(expired_items)} item(s) have ALREADY EXPIRED and require immediate disposal!</div>' if expired_items else ''}
                    
                    <div class="summary-box">
                        <strong>Summary:</strong><br>
                        • <strong style="color: #dc3545;">{len(expired_items)}</strong> items already expired<br>
                        • <strong style="color: #fd7e14;">{len(expiring_soon)}</strong> items expiring within 30 days
                    </div>
                    
                    <p><strong>Items requiring attention:</strong></p>
                    
                    <table>
                        <thead>
                            <tr>
                                <th>Product Name</th>
                                <th style="text-align: center;">Batch/Lot</th>
                                <th style="text-align: center;">Quantity</th>
                                <th style="text-align: center;">Expiry Date</th>
                                <th style="text-align: center;">Status</th>
                            </tr>
                        </thead>
                        <tbody>
                            {items_html}
                        </tbody>
                    </table>
                    
                    <div class="legend">
                        <strong>Status Legend:</strong><br>
                        <span style="background-color: #dc3545; color: white; padding: 2px 6px; border-radius: 3px; font-size: 11px;">● EXPIRED</span> Items past expiry date - dispose immediately<br>
                        <span style="background-color: #dc3545; color: white; padding: 2px 6px; border-radius: 3px; font-size: 11px;">● 0-7 days</span> Critical - use immediately or prepare for disposal<br>
                        <span style="background-color: #ffc107; color: white; padding: 2px 6px; border-radius: 3px; font-size: 11px;">● 8-14 days</span> High priority - use soon<br>
                        <span style="background-color: #fd7e14; color: white; padding: 2px 6px; border-radius: 3px; font-size: 11px;">● 15-30 days</span> Medium priority - plan usage
                    </div>
                    
                    <div class="alert-box">
                        <strong>📋 Recommended Actions:</strong>
                        <ul style="margin: 10px 0;">
                            <li><strong>Expired items:</strong> Remove from active inventory and dispose according to hazard class guidelines</li>
                            <li><strong>Critical (7 days):</strong> Use immediately or transfer to training use if appropriate</li>
                            <li><strong>Expiring soon:</strong> Apply FEFO (First Expired, First Out) principle</li>
                            <li><strong>Documentation:</strong> Record all disposals in the system</li>
                        </ul>
                    </div>
                    
                    <p><small>Report generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</small></p>
                </div>
                <div class="footer">
                    <p>NFSL Inventory Management System - Daily Automated Alert<br>
                    This email was sent to: {self.config.RecipientEmails}</p>
                </div>
            </div>
        </body>
        </html>
        """
        
        return self.send_email(subject, html_content)


def get_email_service(session) -> Optional[EmailService]:
    """Get configured email service instance"""
    from models import EmailConfiguration
    
    config = EmailConfiguration.get_active_config(session)
    if config:
        return EmailService(config)
    return None