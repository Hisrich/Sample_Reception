import smtplib, ssl

host     = "smtp-relay.brevo.com"
port     = 587
user     = "a557f8001@smtp-brevo.com"   # your brevo account email
password = "xsmtpsib-bc31bf3519824f734f88a876463c7923e3f70f8fd7fb53c8347c72383b59ff01-ZIETN1OtDocdhl14"           # the key from SMTP tab

context  = ssl.create_default_context()

try:
    print("1. Connecting...")
    conn = smtplib.SMTP(host, port, timeout=15)
    conn.ehlo()
    print("2. STARTTLS...")
    conn.starttls(context=context)
    conn.ehlo()
    print("3. Logging in...")
    conn.login(user, password)
    print("✓ Connected successfully!")
    conn.quit()
except Exception as e:
    print(f"✗ Failed: {e}")