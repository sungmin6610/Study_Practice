# 🔬 UCI SECOM 반도체 공정 Autoencoder 기반 이상 탐지 프로젝트 (V2)

고차원 반도체 제조 공정 센서 데이터(**UCI SECOM**)에서 불량(Fail) 웨이퍼를 탐지하고, **센서별 표준화 복원 오차(Z-Score)**를 역추적해 설비 트러블슈팅 우선순위를 도출하는 비지도 학습 기반 이상 탐지 파이프라인 및 인터랙티브 Streamlit 대시보드입니다.

> **핵심 성과 요약**
> 1. **V1 → V2 성능 도약**: `QuantileTransformer(normal) + Clip(-5, 5)` + `L1Loss` + `Train 기준 센서별 Z-Score 정규화`를 통해 **ROC-AUC `0.5508 → 0.6339`**, **PR-AUC `0.3727 → 0.5125`**, **Val P95 F1-Score `0.0862 → 0.2540` (약 2.95배)**을 달성하고, 4개 비교군(`V1 AE`, `Isolation Forest`, `PCA`, `One-Class SVM`)을 모두 상회했습니다.
> 2. **제조 도메인 시계열(Time-Based) 검증**: 과거 60% 학습 → 미래 25% 테스트 검증을 통해 설비 노후화·공정 변동에 따른 **Concept Drift(`-0.0035 → +0.2710`)**를 정량적으로 포착했습니다.
> 3. **운영형 대시보드 & 클라우드 배포 준비**: 실시간 임계값 시뮬레이션, 웨이퍼별 Top 10 원인 센서 진단, 그리고 **신규 CSV 업로드 실시간 추론** 기능을 갖춘 3-Tab Streamlit 웹 앱을 구현했습니다.

---

## 1. 프로젝트 개요

### 문제 정의
- **극심한 클래스 불균형**: 전체 `1,567`건 중 정상(`-1`) `1,463`건(**93.36%**), 불량(`1`) `104`건(**6.64%**)으로 불량 라벨이 매우 희소합니다.
- **고차원 & 노이즈 센서 환경**: `590`개 센서 변수에 결측치, 상수(분산 0) 센서, 그리고 수십만 단위의 극단 센서 스파이크가 혼재되어 있습니다.
- **현장 요구사항**: 불량 여부 판별뿐 아니라 **"어떤 센서가 정상 범위에서 얼마나 벗어났는지"**를 설비 엔지니어가 즉시 확인할 수 있어야 하며, 신규 공정 데이터(CSV)를 올려 바로 진단할 수 있어야 합니다.

### Autoencoder 선정 이유
- 정상 공정 데이터만으로 정상 패턴의 저차원 매니폴드(`16`차원 Bottleneck)를 학습하므로, **불량 데이터가 부족하거나 새로운 유형의 결함(Unseen Anomaly)이 발생해도 탐지 가능**합니다.
- 입력 센서와 복원 센서 간의 차이($|x_i - \hat{x}_i|$)를 센서별로 분해해 **원인 센서 Top 10**을 바로 산출할 수 있습니다.

---

## 2. 프로젝트 구조

```text
.
├── app.py                          # Streamlit 3-Tab 대시보드 (실시간 임계값·단일 진단·CSV 업로드 추론)
├── run_dashboard.bat               # Windows 더블클릭 실행용 배치 파일
├── requirements.txt                # 의존성 패키지 목록 (ucimlrepo 포함)
├── README.md                       # 프로젝트 포트폴리오 문서
├── .gitignore                      # 대용량 CSV 및 캐시 파일 제외 설정
├── .streamlit/
│   └── config.toml                 # Streamlit UI 테마 설정
├── scripts/
│   └── download_secom.py           # ucimlrepo(id=179) 기반 데이터 자동 수집 스크립트
├── data/
│   └── uci-secom.csv               # UCI SECOM 원본 데이터 (1567 x 592, git 제외)
├── src/
│   ├── __init__.py
│   ├── preprocess.py               # Leak-free 전처리 파이프라인 (random / time 분할 지원)
│   ├── model.py                    # 대칭형 Autoencoder 아키텍처 정의
│   ├── train.py                    # 학습 루프(L1Loss), EarlyStopping, Train 센서 오차 통계 저장
│   └── evaluate.py                 # V2 평가, 5종 벤치마크, 시계열 Drift 검증, 시각화 5종 생성
└── artifacts/
    ├── preprocessor.joblib         # Train 기준 fit된 전처리기(컬럼/Imputer/Selector/Scaler)
    ├── best_ae.pth                 # 최적 모델 가중치 + Train 센서별 오차 평균/표준편차
    ├── metrics.json                # 임계값별 성능, 5종 벤치마크, 시계열 검증, Top-10 센서 결과
    ├── loss_curve.png              # Train / Validation L1 손실 곡선
    ├── model_comparison.png        # V1 vs 비교군 vs V2 성능 비교 차트
    ├── time_drift_validation.png   # Random vs Time-based 성능 및 미래 시계열 Drift 타임라인
    ├── error_distribution.png      # 정상 vs 이상 Z-MAE 스코어 분포
    ├── confusion_matrix_roc.png    # 혼동 행렬 및 ROC Curve
    └── top_anomaly_sensors.png     # 최대 스코어 불량 샘플의 Top 10 기여 센서(Z-Score)
```

---

## 3. 데이터 전처리 전략 (`src/preprocess.py`)

Data Leakage를 원천 차단하기 위해 **정상 데이터만 먼저 분할한 뒤 `Train` 데이터 기준으로만 모든 통계량과 변환기를 학습(fit)**했습니다.

1. **시간 컬럼 처리 및 라벨 표준화**
   - `timestamp` (또는 `Time`)를 혼합 포맷(`format="mixed", dayfirst=True`)으로 파싱해 시계열 검증에 활용하고, 모델 입력 피처에서는 제거합니다. `Pass/Fail` 라벨은 정상(`-1`) → `0`, 불량(`1`) → `1`로 변환합니다.
2. **Leak-free 데이터 분할 (`random` / `time` 지원)**
   - **Random Split (`70/15/15`, `random_state=42`)**: 정상 데이터(`1,463`건)만 Train(`1,024`건) / Val(`219`건) / Test_normal(`220`건)으로 분할하고, Test는 `Test_normal + 전체 불량(104건) = 324건`으로 구성합니다.
   - **Time-Based Split (`60/15/25`, 시간순)**: 과거 60% 구간 정상(`864`건) 학습 → 중기 15% 구간 정상(`231`건) 검증 → 미래 25% 구간(`2008-09-29 ~ 2008-10-17`, 총 `392`건: 정상 `368` / 불량 `24`) 전체 테스트로 미래 데이터 누수를 완벽 차단합니다.
3. **Train 기준 Feature Selection & Scaling (`590` → `446`개 피처)**
   - 결측치 비율 **50% 이상** 컬럼 제거: `28`개 제거 (`562`개 유지)
   - 남은 결측치 **중앙값 대치**: `SimpleImputer(strategy="median")`
   - **상수(분산 0) 컬럼** 제거: `VarianceThreshold(threshold=0.0)` 적용으로 `116`개 제거 (**최종 `446`개 센서 유지**)
   - **V2 비선형 분포 정규화 & 이상치 완화**: `QuantileTransformer(n_quantiles=200, output_distribution="normal")` 적용 후 `[-5.0, 5.0]`으로 클리핑

---

## 4. 모델 아키텍처 및 V1 → V2 개선 전략

### 대칭형 Autoencoder 구조 (`src/model.py`)
- **Encoder**: `446 → 128 → 64 → 16 (Bottleneck)`
- **Decoder**: `16 → 64 → 128 → 446`
- 각 은닉층에 `BatchNorm1d`, `LeakyReLU(0.2)`, `Dropout(0.2)`을 적용했습니다.

### V1 대비 V2 핵심 개선 사항 (`src/train.py`, `src/evaluate.py`)
1. **`RobustScaler` → `QuantileTransformer(normal) + Clip(-5, 5)`**: 극단 스파이크(`~1.63e+05`)가 손실과 기울기를 지배하던 문제를 해소했습니다.
2. **`MSELoss` → `L1Loss` (MAE)**: 제곱 오차 대비 이상치에 훨씬 강건하게 정상 공정의 중심 매니폴드를 학습합니다.
3. **단순 평균 오차 → Train 기준 센서별 Z-Score 정규화 (`Z-MAE`)**: 학습 완료 후 `Train` 정상 샘플에서 센서 $j$별 복원 오차 평균 $\mu_j$와 표준편차 $\sigma_j$를 계산해, 추론 시 $z_{i,j} = \frac{|x_{i,j} - \hat{x}_{i,j}| - \mu_j}{\sigma_j}$ 평균으로 이상 점수를 산출함으로써 노이즈가 큰 특정 센서가 이상 점수를 독식하지 않도록 보정했습니다.

![Training Loss Curve](artifacts/loss_curve.png)

---

## 5. 5종 모델 벤치마크 및 평가 결과

### 1) 모델별 성능 비교표 (Random Leak-Free Test: Normal 220 / Anomaly 104)
| Model | ROC-AUC | PR-AUC | Val P95 (P / R / F1) | Val P90 (P / R / F1) |
| :--- | :---: | :---: | :---: | :---: |
| V1 Autoencoder (Baseline) | `0.5508` | `0.3727` | `0.417` / `0.048` / `0.086` | `0.314` / `0.106` / `0.158` |
| Isolation Forest | `0.5728` | `0.4410` | `0.615` / `0.077` / `0.137` | `0.564` / `0.212` / `0.308` |
| PCA (16-d Linear) | `0.5854` | `0.4770` | `0.714` / `0.144` / `0.240` | `0.641` / `0.240` / **`0.350`** |
| One-Class SVM | `0.5999` | `0.4804` | `0.750` / `0.087` / `0.155` | `0.615` / `0.231` / `0.336` |
| **V2 Autoencoder (Improved)** | **`0.6339`** | **`0.5125`** | **`0.727` / `0.154` / `0.254`** | `0.625` / `0.240` / `0.347` |

![Model Comparison](artifacts/model_comparison.png)

### 2) V2 Validation 분위수별 임계값 성능
| 기준 분위수 | Threshold (`Z-MAE`) | Precision | Recall | F1-Score | 탐지 건수 (`Pred+`) | 정탐 (`TP`) |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Val P90 (최적 F1)** | `0.2022` | `0.6250` | `0.2404` | **`0.3472`** | `40` | `25` |
| Val P95 (고정밀) | `0.2519` | `0.7273` | `0.1538` | `0.2540` | `22` | `16` |
| Val P98 | `0.3230` | `0.8571` | `0.0577` | `0.1081` | `7` | `6` |
| Val P99 | `0.3429` | `0.7500` | `0.0288` | `0.0556` | `4` | `3` |

![Error Distribution](artifacts/error_distribution.png)

![Confusion Matrix and ROC](artifacts/confusion_matrix_roc.png)

### 3) 설비 트러블슈팅: 최대 스코어 불량 샘플(`Test #231`) Top 10 기여 센서
![Top Anomaly Sensors](artifacts/top_anomaly_sensors.png)

- 탐지된 실제 불량 웨이퍼 **`Test #231` (`Score = 0.5509`)**에서 **`Attribute 250` (+11.56 σ)**, **`Attribute 388` (+11.54 σ)**, **`Attribute 115` (+11.47 σ)**, **`Attribute 15` (+8.28 σ)** 등이 정상 평균 대비 크게 이탈해 우선 점검 센서로 도출됩니다.

---

## 6. 시계열(Time-Based) 분할 및 설비 Drift 검증

랜덤 분할은 같은 기간의 정상 분포가 Train/Test에 섞여 성능이 낙관적으로 측정될 수 있습니다. 실제 공정 운영 조건을 모사하기 위해 **과거 60% 정상(`864`건) 학습 → 중기 15% 정상(`231`건) 임계값 설정 → 미래 25%(`2008-09-29 ~ 2008-10-17`, 총 `392`건: 정상 `368` / 불량 `24`) 평가**를 수행했습니다.

| 검증 방식 | ROC-AUC | PR-AUC | Val P95 Precision | Val P90 F1-Score | 정상 중앙값 스코어 변화 |
| :--- | :---: | :---: | :---: | :---: | :--- |
| Random Split (70/15/15) | `0.6339` | `0.5125` | `0.7273` | `0.3472` | 안정적 분포 공유 |
| **Time-Based Split (60/15/25 Future)** | `0.4511` | `0.0645` | `0.0820` | `0.1017` | **Train `-0.0035` → Val `0.2166` → Future `0.2710`** |

![Time-Based Drift Validation](artifacts/time_drift_validation.png)

- **핵심 인사이트**: 시간이 지남에 따라 정상 웨이퍼의 복원 오차 중앙값이 **`-0.0035 → 0.2166 → 0.2710`**으로 지속적으로 우상향하는 **공정 Drift(Concept Drift)**가 확인되었습니다.
- 따라서 실제 양산 라인 배포 시에는 고정 모델을 방치하지 않고 **슬라이딩 윈도우 기반 주기적 재학습(Sliding Window Retraining) 및 최근 정상 윈도우 기준 동적 임계값 보정(Adaptive Thresholding)**이 필수적이라는 결론을 검증했습니다.

---

## 7. Streamlit 대시보드 (`app.py`) 주요 기능

1. **📊 전체 성능 및 모델·시계열 검증 탭**: 사이드바 `Z-MAE` / `Validation 분위수(%)` 슬라이더 조절에 따른 Precision/Recall/F1, 혼동 행렬, ROC Operating Point, 스코어 분포 실시간 업데이트 + 5종 모델 벤치마크 + 시계열 Drift 검증 결과 확인.
2. **🔍 단일 웨이퍼 진단 탭**: Test 샘플 선택 시 정상/이상 판정과 함께 Top 10 기여 센서 Z-Score 차트 및 스케일 입력/복원값 비교표 제공.
3. **📤 신규 CSV 실시간 진단 탭**:
   - **테스트용 샘플 CSV(20건: 정상 12 + 불량 8) 1-클릭 다운로드** 제공
   - 새 공정 CSV 업로드 시 저장된 `preprocessor.joblib`과 `best_ae.pth`로 즉시 이상 점수 산출, 결과 CSV 다운로드, 행별 Top 10 원인 센서 시각화 지원 (`Pass/Fail` 컬럼 유무와 무관하게 동작).

---

## 8. 로컬 실행 및 GitHub / Streamlit Cloud 무료 배포 방법

### 로컬 실행
```bash
# 1. 의존성 패키지 설치
pip install -r requirements.txt

# 2. (선택) UCI SECOM 데이터셋 다운로드 -> data/uci-secom.csv
python scripts/download_secom.py

# 3. 전처리 / 학습 / 평가 실행
python src/preprocess.py
python src/train.py
python src/evaluate.py

# 4. Streamlit 대시보드 실행 (또는 run_dashboard.bat 더블클릭)
streamlit run app.py
```

### GitHub & Streamlit Community Cloud 무료 배포
> `data/*.csv`는 `.gitignore`로 제외되어 있으며, `app.py`는 클라우드 부팅 시 `data/uci-secom.csv`가 없으면 `ucimlrepo`를 통해 자동 다운로드하도록 구성되어 있습니다.

1. GitHub에서 새 저장소(Public)를 생성한 뒤 로컬 저장소를 연결·푸시합니다.
   ```bash
   git remote add origin https://github.com/<USERNAME>/<REPO_NAME>.git
   git push -u origin main
   ```
2. [Streamlit Community Cloud](https://share.streamlit.io/)에 GitHub 계정으로 로그인합니다.
3. **New app** → 방금 푸시한 저장소와 브랜치(`main`), Main file path(`app.py`)를 선택하고 **Deploy!**를 클릭합니다.
