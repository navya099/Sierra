# Sierra 평면선형 엔진

Sierra의 **평면선형 설계**와 **도면 출력 → 종평면도 → 프로젝트 평면선형**에서 사용하는 단선 엔진입니다. Sierra를 실행하는 기존 Python 환경에서 동작합니다.

계산식과 DXF 주석 작도 코드는 [navya099/Tacoma-NR의 ab7303a](https://github.com/navya099/Tacoma-NR/tree/ab7303a0e3af76bc9bd45454b4c4ad2d77e07a62)에서 가져왔습니다. 원본 저장소는 MIT 라이선스를 명시합니다.

캔트와 곡선, 측점 계산, 검증, DXF 주석 생성 코드를 포함합니다. 계산에는 좌표 목록을 사용하고, DXF 주석은 메모리에서 생성합니다. 프로젝트 입력과 저장은 Sierra에서 담당합니다.
