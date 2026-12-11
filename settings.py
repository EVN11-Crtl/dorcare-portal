PATIENT_ROLES = ("senior", "caregiver")
CLINIC_ROLES = ("doctor", "nurse")
DESK_ROLES = ("admin", "doctor", "nurse")
ROLE_NAMES = {"senior": "Senior", "caregiver": "Family or caregiver", "admin": "Administrator",
              "doctor": "Doctor", "nurse": "Nurse"}
PER_PAGE = 50
LISTED = {"labs": "t.id, t.user_id, t.test_type, t.status, t.stage, t.stage_note, t.ai_state, t.created",
          "prescriptions": "t.id, t.user_id, '' AS draft, t.status, t.stage, t.stage_note, t.ai_state, "
                           "t.shared_at, t.created",
          "certs": "t.id, t.user_id, t.purpose, t.status, t.stage, t.stage_note, t.created"}
MAGIC = {"pdf": b"%PDF-", "png": b"\x89PNG\r\n\x1a\n", "jpg": b"\xff\xd8\xff"}
PROFILE = {"phone": 30, "birthdate": 10, "sex": 10, "address": 200, "blood_type": 8, "allergies": 300,
           "emergency_name": 100, "emergency_phone": 30}
