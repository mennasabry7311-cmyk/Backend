
# -*- coding: utf-8 -*-
"""
Dental Clinic API - Dentistawy (المعدّلة حسب طلب منونه)
- يعتمد على SQL نصّي (sqlalchemy.text).
- متوافق مع سكيمة dentistawy.sql (appointments / patients / dentists / services / dentist_availabilities ...).
- تحسينات تشغيل:
  * استخدام متغير بيئة DB_URI بدل الهاردكود.
  * خيار لطباعة الاستعلامات عبر SQL_ECHO=1.
  * CORS مقيّد اختياريًا عبر ALLOWED_ORIGINS (افتراضي مفتوح).
  * فحص بسيط لتنسيق التاريخ/الوقت في إنشاء المواعيد.
  * Endpoint لتحديث حالة الموعد (scheduled/completed/canceled) وتسجيل وقت الإلغاء.

لتشغيله:
    pip install flask flask_sqlalchemy flask-cors pymysql
    set DB_URI=mysql+pymysql://root:@127.0.0.1:3306/dentistawy?charset=utf8mb4
    python app.py

لو عندك باسورد للـ root حطيها في الـ DB_URI.
"""

from flask import Flask, request, jsonify
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import text
from flask_cors import CORS
import os
from datetime import datetime

# -----------------------------------------
# App & DB Config
# -----------------------------------------
app = Flask(__name__)

# بيئة التشغيل
DB_URI = os.getenv('DB_URI', 'mysql+pymysql://root:@127.0.0.1:3306/dentistawy?charset=utf8mb4')
SQL_ECHO = os.getenv('SQL_ECHO', '0') == '1'
ALLOWED_ORIGINS = os.getenv('ALLOWED_ORIGINS', '*')

app.config['SQLALCHEMY_DATABASE_URI'] = DB_URI
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['SQLALCHEMY_ECHO'] = SQL_ECHO

# CORS: لو ALLOWED_ORIGINS = '*' يبقى مفتوح، غير كده اكتبّي الدومينات المفصولة بفواصل
if ALLOWED_ORIGINS.strip() == '*':
    CORS(app)
else:
    origins_list = [o.strip() for o in ALLOWED_ORIGINS.split(',') if o.strip()]
    CORS(app, resources={r"/*": {"origins": origins_list}})

# SQLAlchemy
db = SQLAlchemy(app)

# -----------------------------------------
# Utilities
# -----------------------------------------
def validate_time_str(s: str) -> bool:
    """يتأكد إن الوقت بصيغة HH:MM:SS"""
    try:
        datetime.strptime(s, "%H:%M:%S")
        return True
    except Exception:
        return False

def validate_date_str(s: str) -> bool:
    """يتأكد إن التاريخ بصيغة YYYY-MM-DD"""
    try:
        datetime.strptime(s, "%Y-%m-%d")
        return True
    except Exception:
        return False

# -----------------------------------------
# Healthcheck
# -----------------------------------------
@app.get("/test-db")
def test_db():
    """يتحقق من الاتصال ويعيد عدد المرضى."""
    try:
        result = db.session.execute(text("SELECT COUNT(*) FROM patients")).scalar()
        return {"patients": int(result)}
    except Exception as e:
        return {"error": str(e)}, 500

# -----------------------------------------
# Patients - قراءة فقط
# -----------------------------------------
@app.get("/patients-list")
def patients_list():
    """يعرض قائمة المرضى من جدول patients (طبقاً للسكيمة)."""
    rows = db.session.execute(text(
        """
        SELECT patient_id, name, email,
               DATE_FORMAT(date_of_birth, '%Y-%m-%d') AS date_of_birth
        FROM patients
        ORDER BY patient_id
        """
    )).mappings().all()
    return jsonify([dict(r) for r in rows])

# -----------------------------------------
# Services - قراءة فقط
# -----------------------------------------
@app.get("/services-list")
def services_list():
    """يعرض قائمة الخدمات من جدول services."""
    rows = db.session.execute(text(
        """
        SELECT service_id, service_name, price
        FROM services
        ORDER BY service_id
        """
    )).mappings().all()
    return jsonify([dict(r) for r in rows])

# -----------------------------------------
# Appointments - إنشاء متوافق مع السكيمة والتريجر
# -----------------------------------------
@app.post("/appointments-create")
def appointments_create():
    """
    ينشئ موعد جديد في جدول appointments.
    يعتمد على التريجر check_availability في قاعدة البيانات لمنع الحجز خارج فترات الإتاحة.
    يتطلب الحقول:
      patient_id, dentist_id, service_id, location, appointment_time(HH:MM:SS), appointment_date(YYYY-MM-DD)
    """
    data = request.get_json(force=True) or {}
    required = ['patient_id', 'dentist_id', 'service_id', 'location', 'appointment_time', 'appointment_date']
    if not all(k in data for k in required):
        return jsonify({"ok": False, "error": "Missing required fields"}), 400

    # فحص تنسيق التاريخ/الوقت
    if not validate_time_str(data.get("appointment_time", "")):
        return jsonify({"ok": False, "error": "Invalid time format, expected HH:MM:SS"}), 400
    if not validate_date_str(data.get("appointment_date", "")):
        return jsonify({"ok": False, "error": "Invalid date format, expected YYYY-MM-DD"}), 400

    try:
        with db.session.begin():
            db.session.execute(text(
                """
                INSERT INTO appointments
                (patient_id, dentist_id, service_id, location, appointment_time, appointment_date, status)
                VALUES
                (:patient_id, :dentist_id, :service_id, :location, :appointment_time, :appointment_date, 'scheduled')
                """
            ), {
                "patient_id": data["patient_id"],
                "dentist_id": data["dentist_id"],
                "service_id": data["service_id"],
                "location": data["location"],
                "appointment_time": data["appointment_time"],  # "HH:MM:SS"
                "appointment_date": data["appointment_date"],  # "YYYY-MM-DD"
            })
        return jsonify({"ok": True, "message": "Appointment created"}), 201
    except Exception as e:
        # مثال لرسالة محتملة من التريجر: "Appointment outside availability"
        return jsonify({"ok": False, "error": str(e)}), 400

# -----------------------------------------
# Appointments - عرض
# -----------------------------------------
@app.get("/appointments")
def appointments_list():
    """يعرض المواعيد مع معلومات المريض/الطبيب/الخدمة."""
    q = """
        SELECT a.appointment_id, a.patient_id, a.dentist_id, a.service_id,
               a.location,
               DATE_FORMAT(a.appointment_time, '%H:%i') AS appointment_time,
               DATE_FORMAT(a.appointment_date, '%Y-%m-%d') AS appointment_date,
               a.status,
               p.name AS patient_name,
               d.name AS dentist_name,
               s.service_name
        FROM appointments a
        JOIN patients p  ON p.patient_id  = a.patient_id
        LEFT JOIN dentists d ON d.dentist_id = a.dentist_id
        JOIN services s  ON s.service_id  = a.service_id
        ORDER BY a.appointment_date, a.appointment_time
    """
    rows = db.session.execute(text(q)).mappings().all()
    return jsonify([dict(r) for r in rows])

# -----------------------------------------
# Appointments - تحديث حالة الموعد
# -----------------------------------------
@app.patch("/appointments/<int:appointment_id>/status")
def update_appointment_status(appointment_id: int):
    """يعدّل حالة الموعد إلى scheduled/completed/canceled ويحدد وقت الإلغاء لو كانت الحالة canceled."""
    data = request.get_json(force=True) or {}
    new_status = data.get("status")
    allowed = {"scheduled", "completed", "canceled"}
    if new_status not in allowed:
        return jsonify({"ok": False, "error": f"Invalid status. Allowed: {', '.join(sorted(allowed))}"}), 400

    try:
        with db.session.begin():
            if new_status == "canceled":
                res = db.session.execute(text(
                    """
                    UPDATE appointments
                    SET status = 'canceled', canceled_at = CURRENT_TIMESTAMP
                    WHERE appointment_id = :aid
                    """
                ), {"aid": appointment_id})
            else:
                res = db.session.execute(text(
                    """
                    UPDATE appointments
                    SET status = :st
                    WHERE appointment_id = :aid
                    """
                ), {"st": new_status, "aid": appointment_id})
        if res.rowcount == 0:
            return jsonify({"ok": False, "error": "Appointment not found"}), 404
        return jsonify({"ok": True, "message": "Status updated", "appointment_id": appointment_id, "status": new_status})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 400

# -----------------------------------------
# Availability - حسب جدول dentist_availabilities + المواعيد المحجوزة
# -----------------------------------------
@app.get("/available-slots")
def available_slots():
    """
    يعيد الساعات المتاحة لطبيب معين في يوم محدد، بناءً على:
      - dentist_availabilities (فترات الإتاحة)
      - appointments (لطرح المواعيد المحجوزة من الإتاحة)
    باراميترز:
      dentist_id (int), date (YYYY-MM-DD)
    """
    dentist_id = request.args.get('dentist_id', type=int)
    date = request.args.get('date')  # YYYY-MM-DD
    if not dentist_id or not date:
        return jsonify({'error': 'dentist_id and date are required'}), 400

    if not validate_date_str(date):
        return jsonify({'error': 'Invalid date format, expected YYYY-MM-DD'}), 400

    try:
        # فترات الإتاحة لليوم المطلوب
        avail = db.session.execute(text(
            """
            SELECT TIME_FORMAT(start_time, '%H:%i') AS start_time,
                   TIME_FORMAT(end_time,   '%H:%i') AS end_time
            FROM dentist_availabilities
            WHERE dentist_id = :dentist_id AND available_date = :date
            """
        ), {"dentist_id": dentist_id, "date": date}).mappings().all()

        if not avail:
            return jsonify({'date': date, 'dentist_id': dentist_id, 'available_slots': []})

        # أوقات محجوزة كـ "HH:MM"
        booked = db.session.execute(text(
            """
            SELECT TIME_FORMAT(appointment_time, '%H:%i') AS t
            FROM appointments
            WHERE dentist_id = :dentist_id AND appointment_date = :date AND status = 'scheduled'
            """
        ), {"dentist_id": dentist_id, "date": date}).scalars().all()
        booked_set = set(booked)

        # توسيع الفترات إلى ساعات (خطوة كل ساعة) - النهاية غير شاملة
        from datetime import timedelta
        def expand_range(start: str, end: str):
            s = datetime.strptime(start, "%H:%M")
            e = datetime.strptime(end, "%H:%M")
            curr = s
            slots = []
            while curr < e:
                slots.append(curr.strftime("%H:%M"))
                curr += timedelta(hours=1)
            return slots

        all_slots = []
        for a in avail:
            all_slots.extend(expand_range(a['start_time'], a['end_time']))

        # إزالة التكرار وترتيب + طرح المحجوز
        unique_slots = sorted(set(all_slots))
        available = [t for t in unique_slots if t not in booked_set]

        return jsonify({'date': date, 'dentist_id': dentist_id, 'available_slots': available})
    except Exception as e:
        return jsonify({'error': str(e)}), 400

# -----------------------------------------
# Home
# -----------------------------------------
@app.get("/")
def home():
    return jsonify({
        'message': 'Dental Clinic API - Dentistawy',
        'version': '1.1',
        'status': 'Running',
        'db_uri_from_env': bool(os.getenv('DB_URI')),
        'endpoints': {
            'patients': {'list': 'GET /patients-list'},
            'services': {'list': 'GET /services-list'},
            'appointments': {
                'create': 'POST /appointments-create',
                'list': 'GET /appointments',
                'update_status': 'PATCH /appointments/<id>/status {"status": "scheduled|completed|canceled"}'
            },
            'availability': {'slots': 'GET /available-slots?dentist_id=1&date=2025-01-17'},
            'health': 'GET /test-db'
        }
    }), 200


# -----------------------------------------
# Run
# -----------------------------------------
if __name__ == '__main__':
    # لا نستخدم db.create_all() لأن السكيمة موجودة مسبقًا من dump
    app.run(debug=True, port=5000)
