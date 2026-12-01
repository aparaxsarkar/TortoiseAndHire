"""The review page's web app - served on 127.0.0.1 only, by `scripts/review.py`.

Three guards, because the page shows and changes my own data:

- **Host check**: a request whose `Host` isn't the loopback address and port is
  refused, so a web page can't reach this server by rebinding a domain name to
  127.0.0.1 (DNS rebinding).
- **Token**: every change needs `X-Review-Token`, a random value written only
  into the page (kept in the private folder, so a restart doesn't break an open
  tab). Another site can make the
  browser send a request here, but can't read the page to learn the token, and
  a custom header can't be sent cross-site without a CORS preflight, which this
  server never approves.
- **Headers**: no caching, no referrer, nothing framed, scripts only with the
  per-response nonce (Content-Security-Policy).
"""

from __future__ import annotations

import secrets
import uuid
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.review.page import label_page, list_page, queue_page
from app.services.judge_eval import JudgeEvalService, LabelError
from app.services.review import MAX_ANSWER_CHARS, ReviewError, ReviewService

TOKEN_HEADER = "X-Review-Token"
PING = {"app": "tortoiseandhire-review"}  # how `make review` recognises a page already running


class AnswerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(max_length=MAX_ANSWER_CHARS)
    approve: bool = False


class AppliedIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    applied: bool = True


class LabelIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    choice: str | None = Field(default=None, max_length=40)


class SkipIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    skip: bool = True
    reason: str | None = Field(default=None, max_length=500)


def create_app(
    service: ReviewService,
    *,
    token: str,
    port: int,
    labels: JudgeEvalService | None = None,
) -> FastAPI:
    allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def guard(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        if request.headers.get("host", "") not in allowed_hosts:
            return JSONResponse({"detail": "this page is served on localhost only"}, 403)
        nonce = secrets.token_urlsafe(16)
        request.state.nonce = nonce
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; style-src 'unsafe-inline'; "
            f"script-src 'nonce-{nonce}'; connect-src 'self'; img-src 'self'; "
            "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
        )
        return response

    def check(given: str | None) -> None:
        if given is None or not secrets.compare_digest(given, token):
            raise HTTPException(403, "missing or wrong review token")

    def failed(exc: ReviewError) -> HTTPException:
        return HTTPException(404 if "no such" in str(exc) else 400, str(exc))

    @app.get("/ping")
    def ping() -> dict[str, str]:
        return PING

    @app.get("/", response_class=HTMLResponse)
    def queue(request: Request, page: int = 1) -> str:
        cards, pages = service.queue(page=page)
        digest = service.digest()
        return queue_page(
            digest, cards, page=min(max(page, 1), pages), pages=pages, token=token,
            nonce=request.state.nonce,
        )  # fmt: skip

    @app.get("/applied", response_class=HTMLResponse)
    def applied(request: Request) -> str:
        cards = service.applied()
        now = service.digest(new_limit=0).now
        return list_page("applied", cards, now, token=token, nonce=request.state.nonce)

    @app.get("/skipped", response_class=HTMLResponse)
    def skipped(request: Request) -> str:
        cards = service.skipped()
        now = service.digest(new_limit=0).now
        return list_page("skipped", cards, now, token=token, nonce=request.state.nonce)

    @app.get("/label", response_class=HTMLResponse)
    def label(request: Request, only: str = "") -> str:
        cards = labels.cards() if labels is not None else None
        hinted = [c for c in cards or [] if c.hint]
        if only == "hinted" and cards is not None:
            cards = hinted
        return label_page(
            cards,
            hinted=len(hinted),
            only_hinted=only == "hinted",
            token=token,
            nonce=request.state.nonce,
            available=labels is not None,
            notes=labels.notes() if labels is not None else (),
        )

    @app.post("/api/labels/{job_id}", status_code=204)
    def set_label(
        job_id: uuid.UUID, body: LabelIn, x_review_token: str | None = Header(default=None)
    ) -> None:
        check(x_review_token)
        if labels is None:
            raise HTTPException(404, "labelling isn't available - restart make review")
        try:
            labels.label(job_id, body.choice)
        except LabelError as exc:
            raise HTTPException(404 if "no such" in str(exc) else 400, str(exc)) from exc

    @app.post("/api/answers/{draft_id}", status_code=204)
    def save_answer(
        draft_id: uuid.UUID,
        body: AnswerIn,
        x_review_token: str | None = Header(default=None),
    ) -> None:
        check(x_review_token)
        try:
            service.save_answer(draft_id, body.text, approve=body.approve)
        except ReviewError as exc:
            raise failed(exc) from exc

    @app.post("/api/answers/{draft_id}/revert", status_code=204)
    def revert_answer(
        draft_id: uuid.UUID, x_review_token: str | None = Header(default=None)
    ) -> None:
        check(x_review_token)
        try:
            service.revert_answer(draft_id)
        except ReviewError as exc:
            raise failed(exc) from exc

    @app.post("/api/jobs/{job_id}/applied", status_code=204)
    def mark_applied(
        job_id: uuid.UUID, body: AppliedIn, x_review_token: str | None = Header(default=None)
    ) -> None:
        check(x_review_token)
        try:
            service.mark_applied(job_id, applied=body.applied)
        except ReviewError as exc:
            raise failed(exc) from exc

    @app.post("/api/jobs/{job_id}/skip", status_code=204)
    def skip(
        job_id: uuid.UUID, body: SkipIn, x_review_token: str | None = Header(default=None)
    ) -> None:
        check(x_review_token)
        try:
            if body.skip:
                service.skip(job_id, reason=body.reason)
            else:
                service.unskip(job_id)
        except ReviewError as exc:
            raise failed(exc) from exc

    return app
