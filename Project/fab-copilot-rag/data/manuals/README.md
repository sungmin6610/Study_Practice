# 설비 매뉴얼 PDF 저장 규칙

이 디렉토리(`data/manuals/`)에는 FabCopilot RAG 파이프라인에서 인덱싱할 공개 반도체 설비 매뉴얼 PDF를 저장합니다.

## 필수 파일명 규칙

| 파일명 | 대상 설비 | 비고 |
| --- | --- | --- |
| `SMC_HRS.pdf` | 칠러 (Chiller) | SMC Thermo-chiller HRS 시리즈 매뉴얼 |
| `Pfeiffer_HiPace.pdf` | 터보펌프 (Turbomolecular Pump) | Pfeiffer Vacuum HiPace 시리즈 매뉴얼 |
| `Edwards_nXDS.pdf` | 드라이펌프 (Dry Scroll Pump) | Edwards nXDS 시리즈 매뉴얼 |
| `MKS_1479A.pdf` | MFC (Mass Flow Controller) | MKS 1479A / Type 1479 매뉴얼 |

> **주의**: 인덱싱 및 출처 인용 파싱 스크립트가 위 파일명을 기준으로 동작하므로 대소문자 및 파일명을 정확히 맞춰 저장해 주세요.
