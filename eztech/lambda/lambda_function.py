import base64
import json
import os
import re
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from html import escape
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import boto3
from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import ClientError


dynamodb = boto3.resource("dynamodb")
s3 = boto3.client("s3")
ses = boto3.client("ses")

USERS_TABLE = dynamodb.Table(os.environ["USERS_TABLE"])
ORDERS_TABLE = dynamodb.Table(os.environ["ORDERS_TABLE"])
PAYMENTS_TABLE = dynamodb.Table(os.environ["PAYMENTS_TABLE"])
PRODUCTS_TABLE = dynamodb.Table(os.environ["PRODUCTS_TABLE"])
COUNTERS_TABLE = dynamodb.Table(os.environ["COUNTERS_TABLE"])
APPLICATIONS_TABLE = dynamodb.Table(os.environ["APPLICATIONS_TABLE"])

WEBSITE_BUCKET = os.environ.get("WEBSITE_BUCKET", "")
ORDERS_ARCHIVE_BUCKET = os.environ.get("ORDERS_ARCHIVE_BUCKET", "")
SITE_DOMAIN = os.environ.get("SITE_DOMAIN", "eziwebtech.com")
ALLOWED_ORIGIN = os.environ.get("ALLOWED_ORIGIN", "https://eziwebtech.com")
BUSINESS_EMAIL = os.environ.get("BUSINESS_EMAIL", "ezimarts.info@gmail.com")
SENDER_EMAIL = os.environ.get("SENDER_EMAIL", "zahidullah67@gmail.com")
SUPPORT_RECIPIENT = os.environ["SUPPORT_RECIPIENT"]

EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def response(status_code, body):
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "application/json",
            "Cache-Control": "no-store",
            "Access-Control-Allow-Origin": ALLOWED_ORIGIN,
            "Access-Control-Allow-Headers": "Content-Type,Authorization",
            "Access-Control-Allow-Methods": "OPTIONS,GET,POST",
        },
        "body": json.dumps(body, default=str),
    }


def parse_body(event):
    raw = event.get("body") or "{}"
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw).decode("utf-8")
    return json.loads(raw)


def request_method(event):
    """Support API Gateway REST API (v1) and HTTP API (v2) events."""
    return (
        event.get("httpMethod")
        or event.get("requestContext", {}).get("http", {}).get("method")
        or ""
    ).upper()


def request_path(event):
    """Support API Gateway REST API (v1) and HTTP API (v2) events."""
    return event.get("path") or event.get("rawPath") or ""


def clean_text(value, max_length):
    return " ".join(str(value or "").strip().split())[:max_length]


def clean_money(value):
    try:
        return Decimal(str(value or 0))
    except Exception as exc:
        raise ValueError("Invalid amount") from exc


def send_inquiry(recipient, reply_to, subject, message):
    ses.send_email(
        Source=SENDER_EMAIL,
        Destination={"ToAddresses": [recipient]},
        ReplyToAddresses=[reply_to],
        Message={
            "Subject": {"Data": subject, "Charset": "UTF-8"},
            "Body": {"Text": {"Data": message, "Charset": "UTF-8"}},
        },
    )


def send_project_acknowledgment(email, name, service, reference):
    try:
        send_inquiry(
            email, BUSINESS_EMAIL, "We received your project request",
            f"Hi {name},\n\nWe received your request for {service}. Your reference is {reference}.\n\nEZI Web Tech",
        )
        return True
    except ClientError as exc:
        print(json.dumps({
            "operation": "customer_acknowledgment", "reference": reference,
            "code": exc.response["Error"]["Code"],
        }))
        return False


def contact_support(body):
    email = clean_text(body.get("email"), 254).lower()
    name = clean_text(body.get("name"), 100)
    subject = clean_text(body.get("subject"), 150)
    message = str(body.get("message") or "").strip()
    if not EMAIL_RE.fullmatch(email) or not name or not subject or not 1 <= len(message) <= 4000:
        return response(422, {"message": "Enter your name, email, subject, and a message of up to 4,000 characters."})

    try:
        send_inquiry(SUPPORT_RECIPIENT, email, f"EZI Web Tech support: {subject}", f"{name} <{email}>\n\n{message}")
    except ClientError as exc:
        print(json.dumps({"operation": "support_email", "code": exc.response["Error"]["Code"]}))
        return response(503, {"message": "We couldn't send your message. Please try again."})
    return response(200, {"message": "Your message was sent to support."})


def list_applications(owner, query):
    options = {
        "KeyConditionExpression": Key("owner").eq(owner),
        "ScanIndexForward": False,
        "Limit": 20,
        "ProjectionExpression": "applicationId, createdAt, service, #status, invoice",
        "ExpressionAttributeNames": {"#status": "status"},
    }
    cursor = query.get("before", "")
    if cursor:
        if not re.fullmatch(r"\d{20}-[a-f0-9]{32}", cursor):
            return response(400, {"message": "Invalid application cursor"})
        options["ExclusiveStartKey"] = {"owner": owner, "applicationId": cursor}
    result = APPLICATIONS_TABLE.query(**options)
    for application in result["Items"]:
        invoice = application.get("invoice")
        if invoice:
            public_invoice = {key: invoice[key] for key in ("id", "amountCents", "status")}
            public_invoice["stripeStarted"] = bool(invoice.get("stripeSession"))
            public_invoice["stripeAvailable"] = bool(os.environ.get("STRIPE_SECRET_KEY", "").strip())
            public_invoice["zelleAvailable"] = bool(invoice_zelle_recipient(invoice))
            if invoice["status"] == "Awaiting Zelle":
                public_invoice["zelleRecipient"] = invoice["zelleRecipient"]
            application["invoice"] = public_invoice
    return response(200, {
        "applications": result["Items"],
        "next": result.get("LastEvaluatedKey", {}).get("applicationId"),
    })


def submit_application(owner, email, body):
    application_id = clean_text(body.get("applicationId"), 60)
    name = clean_text(body.get("name"), 100)
    service = clean_text(body.get("service"), 150)
    phone = clean_text(body.get("phone"), 40)
    message = str(body.get("message") or "").strip()
    if not re.fullmatch(r"\d{20}-[a-f0-9]{32}", application_id) or not name or not service or not 1 <= len(message) <= 4000:
        return response(422, {"message": "Enter your name, service, and a project description of up to 4,000 characters."})

    item = {
        "owner": owner,
        "applicationId": application_id,
        "email": email,
        "name": name,
        "service": service,
        "phone": phone,
        "message": message,
        "status": "Submitted",
        "createdAt": now_iso(),
    }
    try:
        APPLICATIONS_TABLE.put_item(Item=item, ConditionExpression="attribute_not_exists(applicationId)")
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        return response(200, {"applicationId": application_id})

    try:
        send_inquiry(
            BUSINESS_EMAIL, email, "New EZI Web Tech application",
            f"Reference: {application_id}\nName: {name}\nEmail: {email}\nPhone: {phone}\nService: {service}\n\n{message}",
        )
    except ClientError as exc:
        print(json.dumps({"operation": "application_email", "applicationId": application_id, "code": exc.response["Error"]["Code"]}))
    send_project_acknowledgment(email, name, service, application_id)
    return response(201, {"applicationId": application_id})


def next_sequence(counter_name, start_at=100000):
    result = COUNTERS_TABLE.update_item(
        Key={"counterName": counter_name},
        UpdateExpression="SET currentValue = if_not_exists(currentValue, :start) + :inc",
        ExpressionAttributeValues={
            ":start": Decimal(start_at - 1),
            ":inc": Decimal(1),
        },
        ReturnValues="UPDATED_NEW",
    )
    return str(int(result["Attributes"]["currentValue"]))


def archive_order_to_s3(order):
    if not ORDERS_ARCHIVE_BUCKET:
        return None

    created_at = order.get("createdAt", now_iso())
    key = f"orders/{created_at[:4]}/{created_at[5:7]}/{order['orderId']}.json"
    s3.put_object(
        Bucket=ORDERS_ARCHIVE_BUCKET,
        Key=key,
        Body=json.dumps(order, default=str, indent=2).encode("utf-8"),
        ContentType="application/json",
        ServerSideEncryption="AES256",
    )
    return key


def send_order_emails(order):
    customer_email = order["email"]
    customer_name = escape(order.get("customerName") or "Customer")
    safe_email = escape(customer_email)
    phone = escape(order.get("phone") or "Not provided")
    service = escape(order.get("service") or "New project")
    message = escape(order.get("message") or "Not provided")
    order_id = escape(str(order["orderId"]))

    ses.send_email(
        Source=SENDER_EMAIL,
        Destination={"ToAddresses": [BUSINESS_EMAIL]},
        ReplyToAddresses=[customer_email],
        Message={
            "Subject": {"Data": f"New project request from {order['customerName']}"},
            "Body": {
                "Html": {
                    "Data": f"""
                        <h2>New project request</h2>
                        <p><strong>Reference:</strong> {order_id}</p>
                        <p><strong>Name:</strong> {customer_name}<br>
                        <strong>Email:</strong> {safe_email}<br>
                        <strong>Phone:</strong> {phone}<br>
                        <strong>Service:</strong> {service}</p>
                        <p><strong>Project context:</strong><br>{message}</p>
                    """
                }
            },
        },
    )


def create_user(body):
    email = clean_text(body.get("email"), 254).lower()
    if not EMAIL_RE.match(email):
        return response(400, {"message": "A valid email is required"})

    item = {
        "email": email,
        "name": clean_text(body.get("name"), 100),
        "phone": clean_text(body.get("phone"), 40),
        "createdAt": now_iso(),
    }
    # Authentication must use Cognito; passwords are never saved here.
    USERS_TABLE.put_item(Item=item)
    return response(200, {"message": "User saved", "user": item})


def login_user(body):
    email = clean_text(body.get("email"), 254).lower()
    if not EMAIL_RE.match(email):
        return response(400, {"message": "A valid email is required"})
    result = USERS_TABLE.get_item(Key={"email": email})
    if "Item" not in result:
        return response(404, {"message": "User not found"})
    return response(200, {"message": "Login demo successful", "user": result["Item"]})


def create_order(body):
    # Accept both the original API names and the project form's newer names.
    customer_name = clean_text(body.get("customerName") or body.get("name"), 100)
    email = clean_text(body.get("email"), 254).lower()
    phone = clean_text(body.get("phone"), 40)
    service = clean_text(
        body.get("service") or body.get("helpWith") or body.get("help_with"),
        150,
    )
    message = clean_text(
        body.get("message")
        or body.get("projectContext")
        or body.get("project_context"),
        4000,
    )

    errors = {}
    if len(customer_name) < 2:
        errors["name"] = "Name is required"
    if not EMAIL_RE.match(email):
        errors["email"] = "A valid email is required"
    if not service:
        errors["service"] = "Service is required"
    if not message:
        errors["message"] = "Project context is required"
    if errors:
        return response(422, {"message": "Please correct the form fields", "errors": errors})

    order_id = clean_text(body.get("orderId"), 100) or next_sequence("orders")
    item = {
        "orderId": order_id,
        "email": email,
        "customerName": customer_name,
        "phone": phone,
        "service": service,
        "message": message,
        "source": clean_text(body.get("source") or "website", 100),
        "items": body.get("items") if isinstance(body.get("items"), list) else [],
        "amount": clean_money(body.get("amount", 0)),
        "currency": clean_text(body.get("currency") or "USD", 10).upper(),
        "status": clean_text(body.get("status") or "created", 50),
        "createdAt": now_iso(),
    }
    if service and not item["items"]:
        item["items"] = [{"name": service, "qty": 1, "notes": message}]

    # Saving the request is the required operation. Optional archive/email failures
    # must not cause the browser to submit a duplicate order.
    ORDERS_TABLE.put_item(
        Item=item,
        ConditionExpression="attribute_not_exists(orderId)",
    )

    archive_key = None
    try:
        archive_key = archive_order_to_s3(item)
    except Exception as exc:
        print(json.dumps({"level": "error", "orderId": order_id, "operation": "archive", "error": str(exc)}))

    email_sent = True
    try:
        send_order_emails(item)
    except Exception as exc:
        email_sent = False
        print(json.dumps({"level": "error", "orderId": order_id, "operation": "email", "code": exc.response["Error"]["Code"] if isinstance(exc, ClientError) else type(exc).__name__}))
    acknowledgment_sent = send_project_acknowledgment(email, customer_name, service, order_id)


    return response(
        201,
        {
            "message": "Project request received. Thank you!",
            "order": item,
            "archiveKey": archive_key,
            "emailNotificationSent": email_sent,
            "customerAcknowledgmentSent": acknowledgment_sent,
        },
    )


def save_payment(body):
    payment_id = clean_text(body.get("paymentId"), 100) or f"pay_{uuid.uuid4().hex[:12]}"
    item = {
        "paymentId": payment_id,
        "orderId": clean_text(body.get("orderId"), 100),
        "email": clean_text(body.get("email") or "guest@ezimarts.com", 254).lower(),
        "amount": clean_money(body.get("amount", 0)),
        "currency": clean_text(body.get("currency") or "USD", 10).upper(),
        "provider": clean_text(body.get("provider") or "stripe", 50),
        "status": clean_text(body.get("status") or "pending", 50),
        "providerReference": clean_text(body.get("providerReference"), 200),
        "createdAt": now_iso(),
    }
    PAYMENTS_TABLE.put_item(Item=item)
    return response(200, {"message": "Payment record saved", "payment": item})


def create_checkout(body):
    """Starter endpoint; replace the placeholder URL with a server-created checkout session."""
    amount = clean_money(body.get("amount", 49.99))
    email = clean_text(body.get("email") or "guest@ezimarts.com", 254).lower()
    order_id = f"ord_{uuid.uuid4().hex[:12]}"
    payment_id = f"pay_{uuid.uuid4().hex[:12]}"

    ORDERS_TABLE.put_item(
        Item={
            "orderId": order_id,
            "email": email,
            "items": body.get("items", [{"name": "EZIMarts Website Starter", "qty": 1}]),
            "amount": amount,
            "currency": clean_text(body.get("currency") or "USD", 10).upper(),
            "status": "checkout_started",
            "createdAt": now_iso(),
        }
    )
    PAYMENTS_TABLE.put_item(
        Item={
            "paymentId": payment_id,
            "orderId": order_id,
            "email": email,
            "amount": amount,
            "currency": clean_text(body.get("currency") or "USD", 10).upper(),
            "provider": clean_text(body.get("provider") or "stripe", 50),
            "status": "checkout_started",
            "createdAt": now_iso(),
        }
    )
    return response(
        200,
        {
            "message": "Checkout started. Replace the URL with a real hosted checkout session.",
            "orderId": order_id,
            "paymentId": payment_id,
            "checkoutUrl": "https://checkout.stripe.com/replace-with-real-session-url",
        },
    )


def site_status():
    status = {
        "domain": SITE_DOMAIN,
        "bucket": WEBSITE_BUCKET,
        "tables": {
            "users": USERS_TABLE.name,
            "orders": ORDERS_TABLE.name,
            "payments": PAYMENTS_TABLE.name,
            "products": PRODUCTS_TABLE.name,
        },
    }
    if WEBSITE_BUCKET:
        try:
            s3.head_bucket(Bucket=WEBSITE_BUCKET)
            status["s3"] = "connected"
        except Exception:
            status["s3"] = "not_verified"
    return response(200, status)


def lambda_handler(event, context):
    result = route_request(event, context)
    headers = event.get("headers") or {}
    origin = next((value for name, value in headers.items() if name.lower() == "origin"), None)
    if origin == f"https://www.{SITE_DOMAIN}":
        result["headers"]["Access-Control-Allow-Origin"] = origin
    result["headers"]["Vary"] = "Origin"
    return result


PROJECT_STATUSES = {"Submitted", "In review", "In progress", "Completed", "Need info", "Closed"}
TASK_STATUSES = {"Assigned", "In progress", "Blocked", "Completed", "Cancelled"}


def workforce_staff():
    cognito = boto3.client("cognito-idp")
    users = cognito.get_paginator("list_users_in_group").paginate(
        UserPoolId=os.environ["WORKFORCE_POOL"], GroupName="staff"
    )
    staff = {}
    for page in users:
        for user in page["Users"]:
            if user.get("Enabled"):
                attributes = {item["Name"]: item["Value"] for item in user["Attributes"]}
                staff[attributes["sub"]] = {"id": attributes["sub"], "name": attributes.get("name") or attributes.get("email", user["Username"])}
    return staff


def workforce_items(operation, **options):
    items = []
    while True:
        result = operation(**options)
        items.extend(result["Items"])
        cursor = result.get("LastEvaluatedKey")
        if not cursor:
            return items
        options["ExclusiveStartKey"] = cursor


GUEST_PROJECT_SOURCE = "eziwebtech.com contact form"


def workforce_guest_project(item):
    return {
        "owner": "guest", "applicationId": item["orderId"], "createdAt": item["createdAt"],
        "name": item["customerName"], "email": item["email"], "phone": item.get("phone", ""),
        "service": item["service"], "message": item["message"], "status": item.get("projectStatus", "Submitted"),
    }


def workforce_project(key):
    if key["owner"] == "guest":
        item = ORDERS_TABLE.get_item(Key={"orderId": key["applicationId"]}, ConsistentRead=True).get("Item")
        if item and item.get("source") == GUEST_PROJECT_SOURCE:
            return workforce_guest_project(item)
        return None
    return APPLICATIONS_TABLE.get_item(Key=key, ConsistentRead=True).get("Item")


def stripe_checkout(path, fields=None, key=None):
    secret = os.environ.get("STRIPE_SECRET_KEY", "").strip()
    if not secret:
        raise ValueError("Stripe checkout is not configured.")
    headers = {"Authorization": f"Bearer {secret}"}
    if key:
        headers["Idempotency-Key"] = key
    request = Request(
        "https://api.stripe.com/v1/checkout/sessions" + path,
        data=urlencode(fields).encode() if fields else None,
        headers=headers,
    )
    try:
        with urlopen(request, timeout=8) as result:
            return json.load(result)
    except (HTTPError, URLError, TimeoutError) as exc:
        raise ValueError("Stripe is unavailable. Try again shortly.") from exc


def project_invoice_update(key, invoice, updated):
    try:
        APPLICATIONS_TABLE.update_item(
            Key=key,
            UpdateExpression="SET invoice = :updated",
            ConditionExpression="invoice = :previous",
            ExpressionAttributeValues={":updated": updated, ":previous": invoice},
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        raise ValueError("The invoice changed. Refresh and try again.") from exc


def invoice_zelle_recipient(invoice):
    return invoice.get("zelleRecipient") or os.environ.get("ZELLE_BUSINESS_RECIPIENT", "").strip()


def client_invoice(owner, body, origin):
    key = {"owner": owner, "applicationId": clean_text(body.get("applicationId"), 60)}
    if not key["applicationId"]:
        return response(404, {"message": "Invoice not found."})
    project = APPLICATIONS_TABLE.get_item(Key=key, ConsistentRead=True).get("Item") or {}
    invoice = project.get("invoice")
    if not invoice:
        return response(404, {"message": "Invoice not found."})
    action = body.get("action")
    if invoice["status"] == "Paid":
        return response(200, {"status": "Paid"})

    if action == "chooseZelle":
        recipient = invoice_zelle_recipient(invoice)
        if not recipient or invoice.get("stripeSession"):
            return response(409, {"message": "Zelle is unavailable for this invoice after Stripe checkout has started."})
        if invoice["status"] != "Awaiting Zelle":
            project_invoice_update(key, invoice, {**invoice, "status": "Awaiting Zelle", "zelleRecipient": recipient})
        return response(200, {"status": "Awaiting Zelle"})

    session_id = invoice.get("stripeSession")
    if session_id:
        checkout = stripe_checkout("/" + session_id)
        paid = (
            checkout.get("payment_status") == "paid"
            and checkout.get("amount_total") == int(invoice["amountCents"])
            and checkout.get("currency") == "usd"
            and checkout.get("client_reference_id") == invoice["id"]
        )
        if paid:
            project_invoice_update(key, invoice, {**invoice, "status": "Paid", "paidVia": "Stripe", "paidAt": now_iso()})
            return response(200, {"status": "Paid"})
        if action == "invoiceStatus":
            return response(200, {"status": invoice["status"]})
        if checkout.get("status") == "open":
            return response(200, {"checkoutUrl": checkout["url"]})
        if checkout.get("status") != "expired":
            return response(409, {"message": "A Stripe payment is processing. Check again shortly."})
        updated = {**invoice, "stripeAttempt": uuid.uuid4().hex}
        del updated["stripeSession"]
        project_invoice_update(key, invoice, updated)
        invoice = updated
    elif action == "invoiceStatus":
        return response(200, {"status": invoice["status"]})

    if invoice["status"] != "Due":
        return response(409, {"message": "This invoice is awaiting Zelle verification."})
    card_checkout = stripe_checkout("", {
        "mode": "payment",
        "payment_method_types[0]": "card",
        "client_reference_id": invoice["id"],
        "customer_email": project["email"],
        "line_items[0][price_data][currency]": "usd",
        "line_items[0][price_data][product_data][name]": f"EZI Web Tech invoice {invoice['id']}",
        "line_items[0][price_data][unit_amount]": int(invoice["amountCents"]),
        "line_items[0][quantity]": 1,
        "success_url": origin + "/?" + urlencode({"paid_project": key["applicationId"]}) + "#client-portal",
        "cancel_url": origin + "/#client-portal",
    }, key=invoice["stripeAttempt"])
    project_invoice_update(key, invoice, {**invoice, "stripeSession": card_checkout["id"]})
    return response(200, {"checkoutUrl": card_checkout["url"]})


def set_project_invoice(project, body):
    key = {name: project[name] for name in ("owner", "applicationId")}
    if key["owner"] == "guest":
        return response(422, {"message": "Invoices require a project submitted through the client portal."})
    if body.get("action") == "confirmZelle":
        invoice = project.get("invoice")
        if not invoice or not invoice.get("zelleRecipient") or invoice["status"] != "Awaiting Zelle":
            return response(409, {"message": "There is no unpaid Zelle invoice to confirm."})
        if invoice.get("stripeSession"):
            return response(409, {"message": "This invoice has an existing Stripe checkout. Review it in Stripe before confirming Zelle."})
        reference = clean_text(body.get("reference"), 100)
        if not reference:
            return response(422, {"message": "Enter the bank payment reference after verifying the deposit."})
        project_invoice_update(key, invoice, {**invoice, "status": "Paid", "paidVia": "Zelle", "paidAt": now_iso(), "paymentReference": reference})
        return response(200, {"message": "Zelle payment recorded."})

    amount = str(body.get("amount", "")).strip()
    if not re.fullmatch(r"\d{1,6}(?:\.\d{1,2})?", amount) or not Decimal("0.50") <= Decimal(amount) <= Decimal("999999.99"):
        return response(422, {"message": "Enter a USD amount between $0.50 and $999,999.99."})
    zelle = os.environ.get("ZELLE_BUSINESS_RECIPIENT", "").strip()
    invoice_id = "EZI-" + uuid.uuid4().hex[:16].upper()
    invoice = {
        "id": invoice_id, "amountCents": int(Decimal(amount) * 100), "status": "Due",
        "stripeAttempt": uuid.uuid4().hex, "zelleRecipient": zelle, "createdAt": now_iso(),
    }
    try:
        APPLICATIONS_TABLE.update_item(
            Key=key, UpdateExpression="SET invoice = :invoice",
            ConditionExpression="attribute_exists(applicationId) AND attribute_not_exists(invoice)",
            ExpressionAttributeValues={":invoice": invoice},
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        return response(409, {"message": "This project already has an invoice or is unavailable."})
    return response(201, {"message": "Project invoice created."})


def effective_task_status(status, progress):
    if status == "Assigned" and progress > 0:
        return "In progress"
    return status


def workforce_request(event, method):
    claims = event.get("requestContext", {}).get("authorizer", {}).get("claims") or {}
    actor = claims.get("sub")
    groups = set(re.findall(r"[a-zA-Z0-9_-]+", str(claims.get("cognito:groups", ""))))
    admin = "admin" in groups
    if not actor or not (admin or "staff" in groups):
        return response(403, {"message": "A workforce account with dashboard access is required."})

    tasks = dynamodb.Table(os.environ["WORK_TASKS_TABLE"])
    if method == "GET":
        if admin:
            staff = workforce_staff()
            projects = workforce_items(APPLICATIONS_TABLE.scan)
            guests = workforce_items(ORDERS_TABLE.scan, FilterExpression=Attr("source").eq(GUEST_PROJECT_SOURCE))
            projects.extend(workforce_guest_project(item) for item in guests)
            task_rows = workforce_items(tasks.scan, ConsistentRead=True)
        else:
            staff = {}
            task_rows = workforce_items(
                tasks.query, IndexName="by-assignee", KeyConditionExpression=Key("assignee").eq(actor)
            )
            project_keys = {(row["owner"], row["applicationId"]) for row in task_rows if row["status"] not in {"Completed", "Cancelled"}}
            projects = []
            for owner, application_id in project_keys:
                project = workforce_project({"owner": owner, "applicationId": application_id})
                if project:
                    projects.append({key: project[key] for key in ("applicationId", "service", "status", "createdAt", "message")})
        for task in task_rows:
            task["status"] = effective_task_status(task["status"], task.get("progress", 0))
        return response(200, {"role": "admin" if admin else "staff", "projects": projects, "tasks": task_rows, "staff": list(staff.values())})

    if method != "POST":
        return response(405, {"message": "Method not allowed"})

    body = parse_body(event)
    action = body.get("action")
    if admin and action == "inviteStaff":
        name = clean_text(body.get("name"), 100)
        email = clean_text(body.get("email"), 254).lower()
        if not name or not EMAIL_RE.fullmatch(email):
            return response(422, {"message": "Enter the staff member’s name and email."})
        cognito = boto3.client("cognito-idp")
        pool = os.environ["WORKFORCE_POOL"]
        try:
            cognito.admin_create_user(
                UserPoolId=pool, Username=email, DesiredDeliveryMediums=["EMAIL"],
                UserAttributes=[{"Name": "email", "Value": email}, {"Name": "name", "Value": name}],
            )
        except cognito.exceptions.UsernameExistsException:
            return response(409, {"message": "This email already has a workforce account. Review its access in Cognito."})
        cognito.admin_add_user_to_group(UserPoolId=pool, Username=email, GroupName="staff")
        return response(201, {"message": "Staff invitation sent."})

    if admin and action in {"createTask", "projectStatus", "createInvoice", "confirmZelle"}:
        project_key = {"owner": clean_text(body.get("owner"), 128), "applicationId": clean_text(body.get("applicationId"), 60)}
        project = workforce_project(project_key) if all(project_key.values()) else None
        if not project:
            return response(404, {"message": "Project not found."})
        if action in {"createInvoice", "confirmZelle"}:
            return set_project_invoice(project, body)
        if action == "projectStatus":
            status = body.get("status")
            if status not in PROJECT_STATUSES:
                return response(422, {"message": "Select a valid project status."})
            if project_key["owner"] == "guest":
                ORDERS_TABLE.update_item(
                    Key={"orderId": project_key["applicationId"]}, UpdateExpression="SET projectStatus = :status",
                    ConditionExpression="#source = :source", ExpressionAttributeNames={"#source": "source"},
                    ExpressionAttributeValues={":status": status, ":source": GUEST_PROJECT_SOURCE},
                )
            else:
                APPLICATIONS_TABLE.update_item(
                    Key=project_key, UpdateExpression="SET #status = :status",
                    ConditionExpression="attribute_exists(applicationId)",
                    ExpressionAttributeNames={"#status": "status"}, ExpressionAttributeValues={":status": status},
                )
        else:
            assignee = clean_text(body.get("assignee"), 128)
            title = clean_text(body.get("title"), 200)
            start = datetime.fromisoformat(str(body.get("start", "")))
            due = datetime.fromisoformat(str(body.get("due", "")))
            if not title or not start.tzinfo or not due.tzinfo or start >= due or assignee not in workforce_staff():
                return response(422, {"message": "Enter a title, select active staff, and set a due time after the start."})
            tasks.put_item(Item={
                **project_key, "taskId": uuid.uuid4().hex, "title": title, "assignee": assignee,
                "start": start.astimezone(timezone.utc).isoformat(), "due": due.astimezone(timezone.utc).isoformat(),
                "status": "Assigned", "progress": 0, "note": "", "version": 1,
                "updatedAt": now_iso(), "updatedBy": actor,
            })
        return response(200, {"message": "Saved."})

    if action == "updateTask":
        task_id = clean_text(body.get("taskId"), 32)
        if not re.fullmatch(r"[a-f0-9]{32}", task_id):
            return response(404, {"message": "Task not found."})
        status = body.get("status")
        progress = body.get("progress")
        version = body.get("version")
        allowed_statuses = TASK_STATUSES if admin else TASK_STATUSES - {"Cancelled"}
        if status not in allowed_statuses or type(progress) is not int or not 0 <= progress <= 100 or type(version) is not int:
            return response(422, {"message": "Select a status and enter progress between 0 and 100."})
        values = {
            ":status": effective_task_status(status, progress), ":progress": 100 if status == "Completed" else progress,
            ":note": clean_text(body.get("note"), 2000), ":version": version, ":increment": 1,
            ":now": now_iso(), ":actor": actor,
        }
        condition = "version = :version"
        if not admin:
            condition += " AND assignee = :actor AND #status <> :cancelled"
            values[":cancelled"] = "Cancelled"
        try:
            tasks.update_item(
                Key={"taskId": task_id}, ConditionExpression=condition,
                UpdateExpression="SET #status = :status, progress = :progress, note = :note, updatedAt = :now, updatedBy = :actor ADD version :increment",
                ExpressionAttributeNames={"#status": "status"}, ExpressionAttributeValues=values,
            )
        except ClientError as error:
            if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
            return response(409, {"message": "The task changed or is unavailable. Refresh and try again."})
        return response(200, {"message": "Task updated."})

    return response(403, {"message": "This action requires administrator access."})


def route_request(event, context):
    try:
        method = request_method(event)
        path = request_path(event)

        if method == "OPTIONS":
            return response(200, {"message": "CORS OK"})
        if path.endswith("/workforce"):
            return workforce_request(event, method)
        if path.endswith("/applications"):
            claims = event.get("requestContext", {}).get("authorizer", {}).get("claims") or {}
            if not claims.get("sub") or str(claims.get("email_verified")).lower() != "true":
                return response(403, {"message": "Sign in with a verified email to access your applications."})
            if method == "GET":
                return list_applications(claims["sub"], event.get("queryStringParameters") or {})
            if method == "POST":
                body = parse_body(event)
                if body.get("action") in {"stripeCheckout", "invoiceStatus", "chooseZelle"}:
                    headers = event.get("headers") or {}
                    origin = next((value for name, value in headers.items() if name.lower() == "origin"), None)
                    if origin not in (ALLOWED_ORIGIN, f"https://www.{SITE_DOMAIN}"):
                        origin = ALLOWED_ORIGIN
                    return client_invoice(claims["sub"], body, origin)
                return submit_application(claims["sub"], claims["email"], body)
        if method == "GET" and path.endswith("/status"):
            return site_status()
        if method != "POST":
            return response(405, {"message": "Method not allowed"})

        body = parse_body(event)
        if path.endswith("/users"):
            return create_user(body)
        if path.endswith("/login"):
            return login_user(body)
        if path.endswith("/orders"):
            return create_order(body)
        if path.endswith("/support"):
            return contact_support(body)
        if path.endswith("/payments"):
            return save_payment(body)
        if path.endswith("/checkout"):
            return create_checkout(body)
        return response(404, {"message": "Route not found", "path": path})

    except json.JSONDecodeError:
        return response(400, {"message": "Invalid JSON request"})
    except ValueError as exc:
        return response(400, {"message": str(exc)})
    except Exception as exc:
        request_id = getattr(context, "aws_request_id", "unknown")
        print(json.dumps({"level": "error", "requestId": request_id, "error": str(exc)}))
        return response(500, {"message": "Internal server error", "requestId": request_id})
