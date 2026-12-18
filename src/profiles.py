"""Customer settings. Each customer has its own report layout and folder layout."""

PROFILES = [
    {
        "id": "umi",
        "name": "Union Mosaic",
        "short": "UMI",
        "root": r"D:\Claude\UMI",
        # Heading1 "Hardware : HQ" -> Heading3 "TYPE : DEVICE"; month folder MM-YYYY\SITE\...
        "layout": "site_heading3",
        "folder_map": None,
        "crop_match": False,
        "publish_date": False,
        "readers": (),
        "metric_caption": False,
        "month_hint": "เช่น D:\\Claude\\UMI\\01-2027",
        "folder_warn": "ชื่อโฟลเดอร์ควรเป็นแบบ MM-YYYY เช่น 01-2027 เพื่อให้ตั้งชื่อเดือนบนหน้าปกได้ถูกต้อง",
    },
    {
        "id": "se",
        "name": "SE Survey & Law",
        "short": "SE",
        "root": r"D:\Claude\SE ser",
        # Heading1 "Hardware" / "Software" -> Heading2 "TYPE : DEVICE"; round folder Qn-MM-DD-YYYY\<type>\...
        "layout": "heading2",
        "folder_map": {
            "SE-FW": "fortigate",
            "SE-SW-01": "Switch\\4.251",
            "SE-SW-02": "Switch\\4.252",
            "ESXI-03": "Server\\192.168.4.248",
            "Sangfor Endpoint Secure": "Sangfor EDR",
        },
        "crop_match": True,          # a slot that shows part of a screenshot is cut from the new one
        "old_shape": True,           # new pictures take the old picture's shape (the report crops them in Word)
        "publish_date": True,        # cover date "November 30, 2026" follows the folder date
        "readers": ("instant_on", "esxi"),
        "metric_caption": True,      # read values from the slot captioned Dashboard / Status
        "month_hint": "เช่น D:\\Claude\\SE ser\\Q3-02-28-2027",
        "folder_warn": "ชื่อโฟลเดอร์ควรลงท้ายด้วยวันที่แบบ MM-DD-YYYY เช่น Q3-02-28-2027 เพื่อให้ตั้งเดือนและวันที่บนหน้าปกได้ถูกต้อง",
    },
]

DEFAULT = PROFILES[0]


def get(pid):
    for p in PROFILES:
        if p["id"] == pid:
            return p
    return DEFAULT
