
import json
import os
import boto3
import hmac
import base64
from datetime import datetime, timezone

s3 = boto3.client("s3")


def make_response(status_code, message):
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "application/json"
        },
        "body": json.dumps(message)
    }


def lambda_handler(event, context):

    # 1. Read security configuration
    expected_secret = os.environ.get("WEBHOOK_SECRET")
    bucket_name = os.environ["S3_BUCKET_NAME"]

    if not expected_secret:
        return make_response(500, {
            "error": "Webhook secret is not configured"
        })

    # 2. Read incoming HTTP headers
    headers = event.get("headers") or {}

    received_secret = next(
        (
            value for key, value in headers.items()
            if key.lower() == "x-webhook-secret"
        ),
        ""
    )

    # 3. Verify the shared secret
    if not hmac.compare_digest(
        str(received_secret),
        str(expected_secret)
    ):
        return make_response(401, {
            "error": "Unauthorized request"
        })

    # 4. Read API Gateway request body
    body = event.get("body")

    if not body:
        return make_response(400, {
            "error": "Request body is missing"
        })

    if event.get("isBase64Encoded"):
        body = base64.b64decode(body).decode("utf-8")

    try:
        data = json.loads(body)
    except (json.JSONDecodeError, TypeError):
        return make_response(400, {
            "error": "Invalid JSON request"
        })

    # 5. Extract pipeline information
    run_id = data.get("run_id")

    if not run_id:
        return make_response(400, {
            "error": "run_id is required"
        })

    record = {
        "run_id": str(run_id),
        "workflow": data.get("workflow", "Unknown"),
        "branch": data.get("branch", "Unknown"),
        "status": data.get("status", "completed"),
        "conclusion": data.get("conclusion"),
        "commit": data.get("commit", ""),
        "url": data.get("url", ""),
        "received_at": datetime.now(timezone.utc).isoformat()
    }

    # 6. Save execution record in S3
    object_key = f"pipeline-runs/{run_id}.json"

    try:
        s3.put_object(
            Bucket=bucket_name,
            Key=object_key,
            Body=json.dumps(record, indent=4),
            ContentType="application/json"
        )

        print("Pipeline record saved successfully in S3")

    except Exception as e:
        print(f"S3 saving failed: {str(e)}")
        raise

    # 7. Publish execution status to AWS IoT Core
    iot_status = "failed"

    try:
        iot_data = boto3.client(
            "iot-data",
            region_name="us-east-1",
            endpoint_url=os.environ["IOT_DATA_ENDPOINT"]
        )

        mqtt_message = {
            "run_id": record["run_id"],
            "workflow": record["workflow"],
            "branch": record["branch"],
            "status": record["status"],
            "conclusion": record["conclusion"],
            "commit": record["commit"],
            "url": record["url"],
            "received_at": record["received_at"]
        }

        iot_data.publish(
            topic="devops/pipeline/status",
            qos=0,
            payload=json.dumps(mqtt_message).encode("utf-8")
        )

        iot_status = "published"

        print("Pipeline result published to AWS IoT Core")

    except Exception as e:
        print(f"IoT publishing failed: {str(e)}")

    # 8. Return response
    return make_response(200, {
        "message": "Pipeline record saved successfully",
        "file": object_key,
        "iot_status": iot_status,
        "record": record
    })
