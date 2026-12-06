import logging
import os
import re
import smtplib
import traceback
from collections import defaultdict
from email import encoders
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from urllib.parse import quote

from dotenv import load_dotenv

from processors.order_form import settings_store
from processors.order_form.desktop_paths import norm_name

load_dotenv()

logger = logging.getLogger("groobook.email")
if not logger.handlers:
    _h = logging.StreamHandler()   # stdout/stderr → 런처 로그창
    _h.setFormatter(logging.Formatter("%(asctime)s [메일] %(levelname)s %(message)s"))
    logger.addHandler(_h)
    logger.setLevel(logging.INFO)
    logger.propagate = False

SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 587
SMTP_SSL_PORT = 465
SMTP_TIMEOUT = 30

FILENAME_PATTERN = re.compile(
    r'(\d{4})년\s+(\d{1,2})월\s+(.+?)\s+청구서_(내신교재|소모품(?:\(일반\)|\(교재\))?)(?:\.xlsx?m?)?'
)


def load_campus_emails() -> dict:
    """공통설정 주소록의 이메일을 {정규화한 학원명: 메일} 로 돌려준다 (이메일이 빈 학원은 제외)."""
    book = settings_store.load_settings()["address_book"]
    return {norm_name(a["name"]): a["email"] for a in book if a.get("email")}


def parse_filename(filename: str):
    """파일명에서 (year, month, campus, file_type) 추출. 실패 시 None."""
    match = FILENAME_PATTERN.search(filename)
    if not match:
        return None
    year = match.group(1)
    month = match.group(2).zfill(2)
    campus = match.group(3).strip()
    file_type = match.group(4)
    return year, month, campus, file_type


def scan_files(files: list[dict]) -> dict:
    """
    files: [{"filename": str, "bytes": bytes}, ...]
    반환: {
        "groups": {(year,month,campus): [file_info, ...]},
        "campus_emails": {campus: email},
        "preview": [{"year","month","campus","file_type","email"}, ...]
    }
    """
    campus_emails = load_campus_emails()
    groups = defaultdict(list)
    preview = []

    for f in files:
        parsed = parse_filename(f["filename"])
        if not parsed:
            continue
        year, month, campus, file_type = parsed
        email = campus_emails.get(norm_name(campus), "이메일 없음")
        key = (year, month, campus)
        groups[key].append({
            "filename": f["filename"],
            "bytes": f["bytes"],
            "file_type": file_type,
            "email": email,
        })
        preview.append({
            "year": year,
            "month": month,
            "campus": campus,
            "file_type": file_type,
            "email": email,
        })

    # preview 정렬: 년도 → 월 → 캠퍼스
    preview.sort(key=lambda x: (x["year"], x["month"], x["campus"]))

    return {
        "groups": dict(groups),
        "campus_emails": campus_emails,
        "preview": preview,
    }


def _create_email_body(year: str, month: str, campus: str, additional_msg: str) -> str:
    body = f"""안녕하세요.
그루북 정세동 실장입니다.

{year}년 {month}월 청구서를 보내드리니 확인 바랍니다.
보시고 수정 사항이 있을 경우, 알려주시면 반영하도록 하겠습니다.
"""
    if additional_msg.strip():
        body += f"\n{additional_msg.strip()}\n"

    body += """
감사합니다.

그루북 정세동 드림"""
    return body


def _mask(addr: str) -> str:
    """로그용 메일 주소 마스킹: ab***@gmail.com"""
    name, _, domain = addr.partition("@")
    return f"{name[:2]}***@{domain}" if domain else "***"


class SmtpStepError(Exception):
    """어느 단계(연결/TLS/로그인/발송)에서 실패했는지 담은 예외."""


def _connect_once(address: str, password: str, use_ssl: bool) -> smtplib.SMTP:
    """한 가지 방식으로 연결+로그인. use_ssl=False: 587 STARTTLS, True: 465 SSL."""
    port = SMTP_SSL_PORT if use_ssl else SMTP_PORT
    step = "연결"
    server = None
    try:
        logger.info("SMTP 연결 시작 %s:%s (%s, timeout=%ss, 계정=%s)", SMTP_HOST, port,
                    "SSL" if use_ssl else "STARTTLS", SMTP_TIMEOUT, _mask(address))
        if use_ssl:
            server = smtplib.SMTP_SSL(SMTP_HOST, port, timeout=SMTP_TIMEOUT)
        else:
            server = smtplib.SMTP(SMTP_HOST, port, timeout=SMTP_TIMEOUT)
        if os.getenv("GROOBOOK_SMTP_DEBUG") == "1":
            server.set_debuglevel(1)
        step = "EHLO"
        server.ehlo()
        if not use_ssl:
            step = "STARTTLS"
            server.starttls()
            server.ehlo()
        step = "로그인"
        server.login(address, password)
        logger.info("SMTP 연결·로그인 성공 (포트 %s)", port)
        return server
    except Exception as e:
        logger.error("SMTP %s 단계 실패(포트 %s): %s: %s\n%s", step, port, type(e).__name__, e, traceback.format_exc())
        if server is not None:
            try:
                server.close()
            except Exception:
                pass
        raise SmtpStepError(f"메일 서버 {step} 단계 실패 (포트 {port}, {type(e).__name__}: {e})") from e


def _connect(address: str, password: str) -> smtplib.SMTP:
    """587(STARTTLS) 먼저, 연결 계열 오류(인증 오류 제외)면 465(SSL)로 자동 전환."""
    try:
        return _connect_once(address, password, use_ssl=False)
    except SmtpStepError as first:
        if isinstance(first.__cause__, smtplib.SMTPAuthenticationError):
            raise
        logger.warning("587 실패 — 465(SSL)로 다시 시도합니다.")
        try:
            return _connect_once(address, password, use_ssl=True)
        except SmtpStepError as second:
            raise SmtpStepError(f"{first} / {second}") from second


def _build_message(gmail_address, recipient, year, month, campus, files, additional_msg):
    msg = MIMEMultipart()
    msg["From"] = gmail_address
    msg["To"] = recipient
    msg["Subject"] = f"그루북 {year}년 {month}월 청구서_{campus}"
    msg.attach(MIMEText(_create_email_body(year, month, campus, additional_msg), "plain", "utf-8"))
    for file_info in files:
        part = MIMEBase("application", "octet-stream")
        part.set_payload(file_info["bytes"])
        encoders.encode_base64(part)
        part.add_header("Content-Disposition",
                        f"attachment; filename*=UTF-8''{quote(file_info['filename'], safe='')}")
        msg.attach(part)
    return msg


def send_billing_emails(
    groups: dict,
    additional_msg: str,
    progress_cb=None,
) -> dict:
    """
    groups: {(year,month,campus): [file_info, ...]}
    반환: {"success": int, "fail": int, "errors": [str]}
    연결이 끊기면(SMTPServerDisconnected) 재연결해 해당 학원을 1회 재시도한다.
    """
    def cb(pct, msg):
        if progress_cb:
            progress_cb(pct, msg)

    gmail_address = os.getenv("GMAIL_ADDRESS", "").strip()
    gmail_password = os.getenv("GMAIL_APP_PASSWORD", "").strip()

    if not gmail_address or not gmail_password:
        logger.error(".env 에 GMAIL_ADDRESS/GMAIL_APP_PASSWORD 없음 (cwd=%s, .env 존재=%s)",
                     os.getcwd(), os.path.exists(".env"))
        raise ValueError(".env 파일에 GMAIL_ADDRESS, GMAIL_APP_PASSWORD가 설정되지 않았습니다.")

    cb(10, "메일 서버 연결 중...")
    server = _connect(gmail_address, gmail_password)

    total = len(groups)
    success = 0
    fail = 0
    errors = []

    try:
        for idx, ((year, month, campus), files) in enumerate(groups.items(), start=1):
            pct = 10 + int((idx / total) * 85)
            cb(pct, f"발송 중... ({idx}/{total}) — {campus}")

            recipient = files[0]["email"]
            if recipient == "이메일 없음":
                fail += 1
                errors.append(f"{campus}: 등록된 이메일 없음")
                logger.warning("[%s] 등록된 이메일 없음 — 건너뜀", campus)
                continue

            size = sum(len(f["bytes"]) for f in files)
            logger.info("[%s] 발송 시작 → %s (첨부 %d개, %d bytes)", campus, _mask(recipient), len(files), size)
            msg = _build_message(gmail_address, recipient, year, month, campus, files, additional_msg)
            try:
                for attempt in (1, 2):
                    try:
                        server.send_message(msg)
                        break
                    except smtplib.SMTPServerDisconnected as e:
                        if attempt == 2:
                            raise
                        logger.warning("[%s] 연결 끊김(%s) — 재연결 후 재시도", campus, e)
                        server = _connect(gmail_address, gmail_password)
                success += 1
                logger.info("[%s] 발송 성공", campus)
            except Exception as e:
                fail += 1
                errors.append(f"{campus}: {e}")
                logger.error("[%s] 발송 실패: %s: %s\n%s", campus, type(e).__name__, e, traceback.format_exc())
    finally:
        try:
            server.quit()
        except Exception:
            try:
                server.close()
            except Exception:
                pass

    cb(100, f"완료! 성공 {success}건, 실패 {fail}건")
    return {"success": success, "fail": fail, "errors": errors}
