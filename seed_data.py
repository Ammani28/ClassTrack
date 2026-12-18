"""Initial student roster and default settings seeding for ClassTrack."""

from sqlalchemy.exc import IntegrityError

from extensions import db
from models import AppSetting, Student

INITIAL_STUDENTS = [
    ("24A31A4401", "ALLA PAVITHRA"),
    ("24A31A4402", "ANKANA LEELA GANESWARI BHAVANI"),
    ("24A31A4403", "ASWITHA SAI GADDE"),
    ("24A31A4404", "AVUGUDDI PRAVALIKA"),
    ("24A31A4405", "BANDI MANI SATYA RAGHAVA"),
    ("24A31A4406", "CHANDALA ANUSHA"),
    ("24A31A4407", "DARISI SURYA HARSHITA"),
    ("24A31A4408", "DODDA VANDANA"),
    ("24A31A4409", "DONIPUDI LAKSHMI PRASANNA"),
    ("24A31A4410", "GANTA MADHULATHA"),
    ("24A31A4411", "GOLAGANI RUPA SRI"),
    ("24A31A4412", "GOLLAPALLI MADHU PRIYANKA"),
    ("24A31A4413", "KALLAPALLI SRI BHANDHAVI"),
    ("24A31A4414", "KILLADI PRAVALLIKA"),
    ("24A31A4415", "KOTIPALLI AMMANI"),
    ("24A31A4416", "MADUGULA YAMUNA"),
    ("24A31A4417", "MEDAPATI BHAVYA SRI"),
    ("24A31A4418", "MULAKALA PAVITRA"),
    ("24A31A4419", "NARALA MOHAN SANDHYA"),
    ("24A31A4420", "PAMIDIPALLI SAILAKSHMI"),
    ("24A31A4421", "PETTA SATYA SANGEETHA"),
    ("24A31A4422", "PIDUGU SIRI"),
    ("24A31A4423", "PUTTA DEVI KIRANMAYI"),
    ("24A31A4424", "SAMMITI ANU"),
    ("24A31A4425", "SARAKANAM MANJULA VEERA SIVA DURGA"),
    ("24A31A4426", "SRI VATSAVAYA SAI ISHITHA VARMA"),
    ("24A31A4427", "THOTADA APARNA"),
    ("24A31A4428", "VALLURI SWATHI"),
    ("24A31A4429", "VIJAYA GREESHMA LATHA KANCHARLA"),
    ("24A31A4430", "VUNDAVALLI SURYA AISHWARYAMBICA"),
    ("24A31A4431", "YANAPU PRAVALLIKA"),
    ("24A31A4432", "ADDURI VENKATA SURYA VARDHAN VARMA"),
    ("24A31A4433", "BOKKA SRIRAM KUMAR"),
    ("24A31A4434", "BUDIDA CHARAN SAI"),
    ("24A31A4435", "CHINTA RAGHU VEER"),
    ("24A31A4436", "CHINTHA CHARAN"),
    ("24A31A4437", "CHIRAPA PRABHUKUMAR"),
    ("24A31A4438", "CHOLLA VENKATA SAI AKHIL"),
    ("24A31A4439", "GOLLAPALLI SAI VENKATA DHEERAJ"),
    ("24A31A4440", "GUNTREDDI GUNASHEKHAR"),
    ("24A31A4441", "GUTTHULA SYAM TEJA"),
    ("24A31A4442", "KANUMURI HARITH VENKATA NAGA SAI VARMA"),
    ("24A31A4443", "KETHINEEDI SIVA SAI SASHANTH"),
    ("24A31A4444", "KOMMU GNAN CHARLES"),
    ("24A31A4445", "MAHANTHI SANJAY BABU"),
    ("24A31A4446", "MALLIDI CH SRIHARINADHA VARDHANA REDDY"),
    ("24A31A4447", "MARKONDA PATNAIK SARATH"),
    ("24A31A4448", "MASA CHARAN KUMAR"),
    ("24A31A4449", "MUNUKOTI HARI SAINADH"),
    ("24A31A4450", "MUTHI PRAVEEN"),
    ("24A31A4451", "PALLA VISHAL KUMAR"),
    ("24A31A4452", "PATTA RAJA SAIRAM"),
    ("24A31A4453", "PONNADA HARSHA SRIVARDHAN"),
    ("24A31A4454", "RACHAMADUGU PREM SAI"),
    ("24A31A4455", "RAJALA YOGI"),
    ("24A31A4456", "RAMANA VEERA BABU"),
    ("24A31A4457", "RAMU PAVAN VENKATA SRI GANESH"),
    ("24A31A4458", "REVANTH VIHARI YADAV PALLA"),
    ("24A31A4459", "SARIPELLA RAM GOPAL VARMA"),
    ("24A31A4460", "SUNKARA KARTHIKEYA"),
    ("24A31A4461", "SURAMPUDI SANTHOSH"),
    ("24A31A4462", "THELLA ARMAN"),
    ("24A31A4463", "UPPU VEERABHADRA"),
    ("24A31A4464", "VEERA MANOJ BANDARU"),
    ("24A31A4465", "YANNAMAREDDY SANTOSH REDDY"),
    ("24A31A4466", "YENDRU SAI VENKAT"),
    ("25A35A4401", "CHANDRA LAVANYA"),
    ("25A35A4402", "GOWROJU GUNASRI"),
    ("25A35A4403", "JODA DHEENA"),
    ("25A35A4404", "GADI NAGESWARA RAO"),
    ("25A35A4405", "MYNAM SRI RAM"),
    ("25A35A4406", "SURAMPUDI VINAY KUMAR"),
]

DEFAULT_SETTINGS = {
    "institution_name": "Pragati Engineering College",
    "year_of_study": "3rd B.Tech",
    "department": "CSE (Data Science)",
    "section": "III-A",
    "class_name": "3rd B.Tech — CSE (Data Science) — Section III-A",
    "academic_year": "2026–2027",
    "min_attendance_threshold": "75",
    "warning_threshold": "65",
}

_LEGACY_DEFAULT_VALUES = {
    "class_name": {"II B.Tech - CSE (Data Science)"},
    "academic_year": {"2025-2026"},
    "institution_name": {"College Attendance Portal"},
}


def ensure_default_settings() -> None:
    """Insert default settings keys or upgrade legacy defaults to current class metadata."""
    changed = False
    for key, val in DEFAULT_SETTINGS.items():
        row = db.session.get(AppSetting, key)
        if row is None:
            db.session.add(AppSetting(key=key, value=val))
            changed = True
        elif row.value in _LEGACY_DEFAULT_VALUES.get(key, set()):
            row.value = val
            changed = True
    if changed:
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()


def ensure_initial_students() -> None:
    """Seed the initial 72-student roster only when the students table is empty."""
    if Student.query.count() > 0:
        return
    for roll_number, full_name in INITIAL_STUDENTS:
        db.session.add(
            Student(
                roll_number=roll_number.strip().upper(),
                full_name=full_name.strip(),
                is_active=True,
            )
        )
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()


def get_settings_dict() -> dict[str, str]:
    """Return all application settings merged with defaults."""
    settings = dict(DEFAULT_SETTINGS)
    for row in AppSetting.query.all():
        settings[row.key] = row.value
    return settings
