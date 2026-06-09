import pytest
import json
import uuid
import httpx
from gateway.main import app
from processing.main import process_message
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete
from shared.database import get_db_components, init_db
from shared.models import DBUser, DocumentChunk

# This test requires real local infrastructure (Postgres, MinIO, RabbitMQ)
# and a valid GEMINI_API_KEY in the .env file.


@pytest.fixture
async def db_session():
    await init_db()  # Create tables idempotently

    _, session_factory = get_db_components()
    async with session_factory() as session:
        yield session


@pytest.fixture
async def async_client():
    # Use httpx.AsyncClient with the explicit ASGI app to avoid event-loop conflicts.
    # We use ASGITransport explicitly for newer httpx versions
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest.mark.asyncio
async def test_full_rag_lifecycle_real_data(
    db_session: AsyncSession, async_client: httpx.AsyncClient
):
    """
    E2E scenario:
    1. Register & Login
    2. Upload real PDF
    3. Simulate worker processing (Real Embeddings/NER)
    4. Query RAG (Real Gemini answer)
    5. Cleanup
    """
    # --- STEP 1: Register & Login ---
    email = f"e2e_{uuid.uuid4().hex[:8]}@test.com"
    password = "secret_password"

    reg_resp = await async_client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "full_name": "E2E Tester"},
    )
    assert reg_resp.status_code == 200
    print("Registration response:", reg_resp.json())
    login_resp = await async_client.post(
        "/api/v1/auth/login", data={"username": email, "password": password}
    )
    assert login_resp.status_code == 200
    token = login_resp.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    print("Login response:", login_resp.json())
    # --- STEP 2: Upload Document ---
    import fitz

    # Create a real PDF in memory with extractable text
    pdf_doc = fitz.open()
    page = pdf_doc.new_page()
    page.insert_text((50, 50), "This is E2E test document content for RAG.")
    pdf_content = pdf_doc.write()
    pdf_doc.close()

    files = {"files": ("e2e_test.pdf", pdf_content, "application/pdf")}

    upload_resp = await async_client.post(
        "/api/v1/upload_documents/", files=files, headers=headers
    )
    assert upload_resp.status_code == 202
    task_id = upload_resp.json()["tasks"][0]["task_id"]
    print("Upload response:", upload_resp.json())

    # --- STEP 3: Manually Trigger Processing ---
    class MockMessage:
        def __init__(self, body):
            self.body = body

        def process(self):
            class Context:
                async def __aenter__(self):
                    return self

                async def __aexit__(self, *args):
                    pass

            return Context()

    print("Processing document...")
    payload = {
        "document_id": task_id,
        "tenant_id": email,
        "file_path": f"{email}/{task_id}_e2e_test.pdf",
    }

    msg = MockMessage(json.dumps(payload).encode())
    await process_message(msg)
    print("Processing complete.")
    # Verify chunks exist in DB
    result = await db_session.execute(
        select(DocumentChunk).where(DocumentChunk.document_id == task_id)
    )
    chunks = result.scalars().all()
    assert len(chunks) > 0, "No chunks were created in the database!"
    print("Chunks created:", len(chunks))
    # --- STEP 4: Query via RAG ---
    query_payload = {
        "question": "What is the content of the uploaded document?",
        "top_k": 3,
    }
    query_resp = await async_client.post(
        "/api/v1/query/", json=query_payload, headers=headers
    )

    assert query_resp.status_code == 200
    data = query_resp.json()
    assert "answer" in data
    assert data["confidence_score"] > 0
    print(f"[*] RAG Answer: {data['answer']}")

    # --- STEP 5: Document Management (Listing & Deletion) ---
    list_resp = await async_client.get("/api/v1/documents/", headers=headers)
    assert list_resp.status_code == 200
    doc_ids = [d["document_id"] for d in list_resp.json()["documents"]]
    assert task_id in doc_ids

    # IMPORTANT: Clear rate limiter for the current test IP to avoid 429 on final steps
    # Request history is mocked globally now

    del_resp = await async_client.delete(
        f"/api/v1/documents/{task_id}", headers=headers
    )
    assert del_resp.status_code == 200

    # Final DB check
    result_cleanup = await db_session.execute(
        select(DocumentChunk).where(DocumentChunk.document_id == task_id)
    )
    assert len(result_cleanup.scalars().all()) == 0

    # User Cleanup
    await db_session.execute(delete(DBUser).where(DBUser.email == email))
    await db_session.commit()

    print(f"[*] E2E Lifecycle test PASSED for user {email}")
