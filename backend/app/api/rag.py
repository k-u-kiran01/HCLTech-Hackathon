"""
Agentic RAG REST endpoints (Agent 1 — Contract §5.2 & §5.3).

Endpoints:
- POST /api/chat                  -> 200 ChatResponse
- POST /api/analyze               -> 200 AnalyzeResponse
- POST /api/generate-tests        -> 200 GenerateTestsResponse
- GET  /api/conversations/{repo_id} -> 200 ConversationHistoryResponse

Concurrency & architecture notes:
- Every endpoint is declared as a plain synchronous `def` so FastAPI runs it in
  its worker threadpool (the orchestrator makes blocking Gemini/retrieval calls).
- Never imports `app.agent` directly; obtains the orchestrator exclusively via
  `app.interfaces.load_orchestrator()`.
- Enforces authentication, repository ownership (403), and readiness (409)
  before invoking the orchestrator.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.deps import get_owned_repository, require_ready
from app.api.errors import api_error
from app.auth.security import get_current_user
from app.config import settings
from app.db.crud import (
    create_conversation,
    get_conversation,
    get_recent_conversation_turns,
    list_conversations_for_repo,
    repo_to_context,
    save_chat_exchange,
)
from app.db.database import get_db
from app.db.models import User
from app.interfaces import load_orchestrator
from app.schemas.rag import (
    AnalyzeRequest,
    AnalyzeResponse,
    ChatRequest,
    ChatResponse,
    ConversationHistoryResponse,
    ErrorCode,
    GenerateTestsRequest,
    GenerateTestsResponse,
)

router = APIRouter(prefix="/api", tags=["Agentic RAG"])


@router.post("/chat", response_model=ChatResponse)
def chat(
    request: ChatRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ChatResponse:
    """
    Run a multi-turn, evidence-grounded agentic RAG chat turn against an ingested repository.
    """
    # 1. Verify ownership (404 / 403) and readiness (409).
    repo = get_owned_repository(request.repo_id, current_user, db)
    require_ready(repo)

    # 2. Load existing conversation (must match both repo and user) or start a new one.
    if request.conversation_id:
        conversation = get_conversation(
            db,
            conversation_id=request.conversation_id,
            repo_id=repo.repo_id,
            owner_user_id=current_user.user_id,
        )
        if conversation is None:
            raise api_error(
                status.HTTP_404_NOT_FOUND,
                ErrorCode.NOT_FOUND,
                f"Conversation '{request.conversation_id}' was not found for this repository.",
            )
    else:
        title = request.query.strip().splitlines()[0][:100] or "New Conversation"
        conversation = create_conversation(
            db,
            repo_id=repo.repo_id,
            owner_user_id=current_user.user_id,
            title=title,
        )

    # 3. Load bounded recent conversation turns (oldest first) for follow-up context.
    history = get_recent_conversation_turns(
        db,
        conversation.conversation_id,
        limit=settings.agent_history_turns,
    )

    # 4. Delegate reasoning to Agent 3's orchestrator (or StubAgenticOrchestrator).
    #    GeminiUnavailableError propagates to our 503 LLM_UNAVAILABLE handler.
    orchestrator = load_orchestrator()
    response = orchestrator.run_chat(
        request,
        conversation.conversation_id,
        history,
        repo_to_context(repo),
    )

    # 5. Persist both user and assistant messages (with citations, findings, traces, budget).
    save_chat_exchange(
        db,
        conversation=conversation,
        user_query=request.query,
        assistant_response=response,
    )

    return response


@router.post("/analyze", response_model=AnalyzeResponse)
def analyze(
    request: AnalyzeRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AnalyzeResponse:
    """
    Run a structured engineering analysis (`multimodal_analysis`, `impact_analysis`,
    `root_cause_analysis`, `security_analysis`, or `code_understanding`).
    """
    repo = get_owned_repository(request.repo_id, current_user, db)
    require_ready(repo)

    orchestrator = load_orchestrator()
    return orchestrator.run_analysis(request, repo_to_context(repo))


@router.post("/generate-tests", response_model=GenerateTestsResponse)
def generate_tests(
    request: GenerateTestsRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> GenerateTestsResponse:
    """
    Generate suggested unit tests for manual review only (NEVER auto-executed).
    """
    repo = get_owned_repository(request.repo_id, current_user, db)
    require_ready(repo)

    orchestrator = load_orchestrator()
    response = orchestrator.generate_tests(request, repo_to_context(repo))

    # Hard safety invariant (contract §4.2 & Agent 1 Phase 4):
    # suggested tests are strictly for human review and must never claim auto-execution.
    if response.auto_executed is not False or response.manual_review_required is not True:
        raise api_error(
            status.HTTP_500_INTERNAL_ERROR,
            ErrorCode.INTERNAL_ERROR,
            "Test generation safety invariant violated.",
        )

    return response


@router.get("/conversations/{repo_id}", response_model=ConversationHistoryResponse)
def get_conversations(
    repo_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConversationHistoryResponse:
    """Return all saved conversations and ordered messages for an owned repository."""
    repo = get_owned_repository(repo_id, current_user, db)
    conversations = list_conversations_for_repo(
        db,
        repo_id=repo.repo_id,
        owner_user_id=current_user.user_id,
    )
    return ConversationHistoryResponse(
        repo_id=repo.repo_id,
        conversations=conversations,
    )
