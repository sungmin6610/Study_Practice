# FabCopilot Project Rules (Immutable)

이 문서는 **FabCopilot (반도체 설비·CS 폐쇄망 RAG 트러블슈팅 어시스턴트)** 프로젝트 전반에 적용되는 불변 규칙입니다.

## 1. 폐쇄망(Air-gapped) LLM 원칙
- 반도체 팹 폐쇄망 환경을 가정하므로 **런타임 코드에서 외부 유료 LLM API(OpenAI, Anthropic Claude, Google Gemini 등) 호출을 절대 금지**합니다.
- 모든 LLM 추론은 로컬 **Ollama (`http://localhost:11434`)** 엔드포인트만 사용합니다.

## 2. 로컬 LLM 모델 및 생성 파라미터 고정
- 기본 모델: `gemma4:latest` (대안 모델: `qwen3.5:9b`)
- Temperature: `0.0` ~ `0.1` 범위로 고정하여 재현성과 사실 기반 응답을 보장합니다.

## 3. VRAM OOM 방지 임베딩·리랭커 설정
- 12GB VRAM 환경에서의 OOM(Out of Memory)을 방지하기 위해 임베딩 모델(`BAAI/bge-m3`)과 리랭커 모델(`BAAI/bge-reranker-v2-m3`)의 기본 디바이스는 **`EMBED_DEVICE="cpu"`** 로 설정합니다.

## 4. 핵심 백엔드 모듈 엄격 분리
- 아래 세 책임 영역은 서로 침범하지 않도록 모듈을 엄격히 분리합니다.
  - 정형 SQL 조회/관리: `db_service.py`
  - 비정형 RAG 검색/생성: `rag_service.py`
  - 안전·에스컬레이션 게이트: `safety_gate.py`

## 5. 안전 배너 및 출처 인용의 결정론적 제어
- **LOTO(Lockout/Tagout)·고위험 작업 안전 배너** 출력과 **출처 인용 형식 검증(`[p.XX]`, `[HIST-YYYY-XXXX]`)**은 LLM 프롬프트에만 의존하지 않고 **Python 코드 레벨에서 결정론적으로 제어·검증**합니다.

## 6. 설계 및 테스트 선행 원칙
- 백엔드 모듈 구현 전 반드시 **Implementation Plan**을 먼저 작성합니다.
- 모든 백엔드 모듈에는 엣지 케이스를 포함한 **`pytest` 단위 테스트**를 반드시 동반합니다.
