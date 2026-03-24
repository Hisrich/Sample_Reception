from flask import Flask, render_template, request, jsonify, redirect, url_for, session
from functools import wraps
import requests
import subprocess
import threading
import time
import signal
import sys
import os
from dotenv import load_dotenv
from datetime import datetime, timedelta

load_dotenv()

# ==================== MASTER APP CONFIGURATION ====================

app = Flask(__name__)
app.config['SECRET_KEY'] = os.getenv('SECRET_KEY', 'nfsl-master-secret-key-change-in-production')
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(hours=24)

# Service registry - define all your microservices here
# Update this as you add new services
SERVICES = {
    'inventory': {
        'name': 'Inventory Management',
        'port': 5001,
        'file': 'Services/Inventory/main.py',
        'process': None,
        'description': 'Manage products, inventory, and stock levels'
    },
    'bacteriology': {
        'name': 'Bacteriology',
        'port': 5002,
        'file': 'Services/Sample_Reception/app.py',
        'process': None,
        'description': 'Sample reception'
    },
    # 'reports': {
    #     'name': 'Reports & Analytics',
    #     'port': 5003,
    #     'file': 'Services/Reports/main.py',
    #     'process': None,
    #     'description': 'Generate and view inventory reports'
    # },
    # 'quality': {
    #     'name': 'Quality Management',
    #     'port': 5004,
    #     'file': 'Services/Quality/main.py',
    #     'process': None,
    #     'description': 'Quality assurance and compliance tracking'
    # },
    # 'media': {
    #     'name': 'Media Preparation',
    #     'port': 5005,
    #     'file': 'Services/Media/main.py',
    #     'process': None,
    #     'description': 'Media preparation and recipe management'
    # },
}

# Global flag for graceful shutdown
shutdown_event = threading.Event()
service_processes = {}

# Track service health
service_health = {key: False for key in SERVICES.keys()}


# ==================== SERVICE AVAILABILITY CHECK ====================

def is_service_available(service_key):
    """Check if a service is running and responding"""
    try:
        service = SERVICES.get(service_key)
        if not service:
            return False
        
        response = requests.get(
            f"http://127.0.0.1:{service['port']}/health",
            timeout=2
        )
        service_health[service_key] = response.status_code == 200
        return response.status_code == 200
    except:
        service_health[service_key] = False
        return False


# ==================== MASTER APP ROUTES ====================

@app.route('/')
def index():
    """Home page - show home.html"""
    return render_template('home.html')


@app.route('/inventory')
def redirect_to_inventory():
    """Redirect to inventory service"""
    # Check if inventory service is available
    return redirect(f"http://127.0.0.1:{SERVICES['inventory']['port']}/login")


@app.route('/service/<service_key>')
def redirect_to_service(service_key):
    """Redirect to a specific service"""
    if service_key not in SERVICES:
        return render_template('404.html'), 404
    
    service = SERVICES[service_key]
    
    # Check if service is available
    if not is_service_available(service_key):
        return render_template('service_unavailable.html', 
                             service_name=service['name']), 503
    
    # Redirect to service
    return redirect(f"http://localhost:{service['port']}")


@app.route('/services')
def services_list():
    """JSON endpoint showing service status"""
    services_status = {}
    
    for key, service in SERVICES.items():
        services_status[key] = {
            'name': service['name'],
            'port': service['port'],
            'available': is_service_available(key),
            'description': service['description']
        }
    
    return jsonify(services_status)


@app.route('/health')
def health_check():
    """Health check endpoint for monitoring"""
    services_status = {}
    
    for key in SERVICES.keys():
        services_status[key] = is_service_available(key)
    
    return jsonify({
        'master': 'healthy',
        'services': services_status,
        'timestamp': datetime.now().isoformat()
    })


# ==================== SERVICE MANAGEMENT ====================

def start_service(service_key):
    """Start a specific service as a subprocess"""
    if service_key not in SERVICES:
        print(f"❌ Unknown service: {service_key}")
        return False
    
    service = SERVICES[service_key]
    service_file = service['file']
    
    # Check if file exists
    if not os.path.exists(service_file):
        print(f"⚠️  Service file not found: {service_file}")
        print(f"    (This is OK if you haven't created {service_key} service yet)")
        return False
    
    try:
        print(f"🚀 Starting {service['name']} on port {service['port']}...")
        
        # Start the service as a subprocess
        service_file = os.path.abspath(service['file'])  

        process = subprocess.Popen(
            [sys.executable, service_file],
            cwd=os.path.dirname(service_file),  
            stdout=None,   #
            stderr=None,
            preexec_fn=os.setsid if sys.platform != 'win32' else None
        )
        
        service_processes[service_key] = process
        SERVICES[service_key]['process'] = process
        
        # Wait a moment for the service to start
        time.sleep(40)
        
        # Check if service is responding
        if is_service_available(service_key):
            print(f"✅ {service['name']} started successfully")
            return True
        else:
            print(f"⏳ {service['name']} started but not responding yet")
            return True  
    
    except Exception as e:
        print(f"❌ Error starting {service['name']}: {e}")
        return False


def stop_service(service_key):
    """Stop a specific service"""
    if service_key not in service_processes:
        return
    
    try:
        process = service_processes[service_key]
        service_name = SERVICES[service_key]['name']
        
        print(f"🛑 Stopping {service_name}...")
        
        if sys.platform == 'win32':
            process.terminate()
        else:
            os.killpg(os.getpgid(process.pid), signal.SIGTERM)
        
        process.wait(timeout=5)
        print(f"✅ {service_name} stopped")
    
    except Exception as e:
        print(f"⚠️  Error stopping service: {e}")
        try:
            process.kill()
        except:
            pass


def start_all_services():
    """Start all configured services that have app.py files"""
    print("STARTING SERVICES")
    
    for service_key in SERVICES.keys():
        start_service(service_key)
        time.sleep(1)  # Stagger startup
    
    print("\n" + "="*60)
    print("SERVICE STARTUP COMPLETE")
    print("="*60 + "\n")


def stop_all_services():
    """Stop all running services"""
    for service_key in list(service_processes.keys()):
        stop_service(service_key)
    


def signal_handler(sig, frame):
    """Handle Ctrl+C gracefully"""
    stop_all_services()
    sys.exit(0)


# ==================== ERROR HANDLERS ====================

@app.errorhandler(404)
def not_found(error):
    return render_template('404.html'), 404


@app.errorhandler(500)
def server_error(error):
    return render_template('500.html'), 500


# ==================== MAIN ====================

if __name__ == '__main__':
    # Register signal handler for graceful shutdown
    signal.signal(signal.SIGINT, signal_handler)
    
    # Start all services
    start_all_services()
    
    # Print access info
    print(f"\n🏠 Master App:        http://localhost:5000")
    print(f"📦 Inventory Service: http://localhost:5001")
    print()
    
    for key, service in SERVICES.items():
        status = "✅" if is_service_available(key) else "❌"
        print(f"{status} {service['name']:<25} http://127.0.0.1:{service['port']}")
    
    
    # Start the master app
    app.run(
        debug=True,
        host='0.0.0.0',
        port=5000,
        use_reloader=False  # Prevent double execution
    )