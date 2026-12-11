# Undroid 원격 세션

[제어 화면](https://undroid.bbear.kr/control)에서 세션 이름을 입력하고 **생성 → 세션 열기**를 선택한다. Android는 호스트 PC의 전용 Chrome 프로필에서 실행된다. 브라우저 탭을 닫아도 계속 실행된다. **저장하고 닫기**는 Android 디스크를 동기화한 후 Chrome을 종료한다. 닫힌 세션을 선택하고 복제본 이름을 입력하면 앱, 앱 데이터 및 브라우저 저장소가 포함된 독립 사본을 만든다. 로그인 정보가 포함된 복제본은 원본 계정을 사용할 수 있다. 웹 서비스에서 재인증을 요구할 수 있다.

제어 화면은 손가락을 누르는 순간부터 Android에 터치를 전달합니다. WebRTC에서는 영상과 같은 연결의 데이터 채널로 입력을 보내고, MP4와 JPG에서는 HTTP로 전달합니다. 영상 아래의 상태 표시에서 Android 화면의 캔버스 직접 캡처와 부팅·설치 안내용 탭 캡처를 구분할 수 있습니다.

## 에이전트 사용

기준 주소는 `https://undroid.bbear.kr/control`이다. JSON 요청은 `Content-Type: application/json`을 사용한다.

| 요청 | 결과 |
| --- | --- |
| POST /login | JSON의 password로 로그인. 응답의 보안 쿠키를 같은 HTTPS 세션에서 재사용한다. |
| GET /api/sessions | 세션 ID, 이름 및 실행 상태 |
| POST /api/sessions | 기본 이미지로 세션 생성. name을 생략하면 빈 기본 이름을 자동 배정 |
| POST /api/sessions/{id}/open | 선택적으로 JSON cpus(2/4), memoryMiB(1024/2048/4096)를 지정해 부팅. 생략하면 저장된 설정으로 연결 |
| GET /api/sessions/{id} | 부팅 상태 ready, stage, APK 진행 상태, 게스트의 부팅 후 인터넷 점검 결과 internet |
| GET /api/sessions/{id}/video.mp4 | 로그인 쿠키로 받는 540×960 H.264 실시간 영상(fMP4, 목표 20 fps, 오디오 없음). 제어 화면은 같은 세션의 인코더를 공유한다. |
| GET /api/sessions/{id}/frame.jpg | 현재 540×960 화면 |
| POST /api/sessions/{id}/tap | 정수 픽셀 x, y |
| POST /api/sessions/{id}/pointer | 실시간 단일 터치. 한 동작에 같은 32자리 소문자 16진수 `gesture`와 정수 `x`, `y`를 사용합니다. `phase`는 down → move 또는 hold → up 또는 cancel 순서입니다. 정지한 채 길게 누를 때는 5초가 지나기 전에 hold를 보냅니다. |
| POST /api/sessions/{id}/swipe | 시작점 x, y 및 끝점 toX, toY |
| POST /api/sessions/{id}/key | key에 back, enter, backspace, tab, space, left, right, up, down 중 하나 |
| POST /api/sessions/{id}/text | text에 인쇄 가능한 ASCII 입력. 다른 문자는 Android 화면 키보드 사용 |
| POST /api/sessions/{id}/apk | APK 파일을 application/vnd.android.package-archive 바이너리로 전송. HTTP 202 후 세션 상태에서 설치 결과 확인 |
| POST /api/sessions/{id}/apk/{upload} | 500 MB(500,000,000바이트)까지 분할 업로드. 파일별 소문자 32자리 UUID(hex)를 사용하고 8 MiB 이하 조각을 순서대로 보낸다. Content-Type은 APK와 동일하고 Content-Range는 bytes 시작-끝/전체바이트. X-Undroid-Extension에는 점을 포함한 원본 확장자를 URL 인코딩해 보내며 대소문자를 보존한다. 확장자가 없으면 빈 값으로 보낸다. 이전 클라이언트용 선택 헤더 X-Undroid-Package-Type은 apk, xapk, apks, apkm 중 하나이며 생략하면 파일 구조로 판별한다. 중간 204, 마지막 202. 공개 도메인의 대용량 파일에는 이 경로를 사용한다. |
| POST /api/sessions/{id}/close | 디스크 저장과 종료 |
| POST /api/sessions/{id}/rename | name으로 이름 변경 |
| POST /api/sessions/{id}/delete | 현재 이름을 name으로 보내 해당 세션과 저장 데이터 삭제 |
| POST /api/sessions/{id}/clone | 닫힌 원본을 JSON의 name으로 복제 |
| POST /logout | 현재 인증 쿠키 폐기 |

하나의 제어 비밀번호로 모든 이름의 세션에 접근한다. 같은 세션에 접속한 에이전트들은 같은 화면과 앱 데이터를 공유한다. 이 빌드에는 Play 스토어가 포함되어 있지 않다. Android 앱은 ARM64 또는 아키텍처 독립 APK를 사용한다.

## 이 PC의 배포

Windows 작업 스케줄러의 Undroid-Session-Control이 사용자 로그인 시 제어 서버를 시작한다. nginx는 /control 및 /control/ 아래 요청을 127.0.0.1:8792로 전달한다. 전용 Chrome은 127.0.0.1:8793에 접속해 로컬 Undroid-T9 빌드를 읽는다. 게스트 웹 통신은 이 전용 런타임의 Wisp 릴레이를 통해 공인 IPv4의 TCP 80·443으로 연결한다. 세션 열기에서 2·4 vCPU와 RAM 1·2·4 GiB를 선택한다. 기본값은 4 vCPU·2 GiB이고 마지막 선택을 세션별로 저장한다. 동시 실행 한도는 두 개이며 닫힌 세션은 디스크에 보관된다.

비밀번호 파일은 %LOCALAPPDATA%\UndroidControl\control-password.txt에 있다. sessions.sqlite는 세션 이름과 로그인 메타데이터를, profiles는 세션별 브라우저 프로필을 보관한다. 이 PC의 Chrome 설치와 프로젝트 가상 환경에 설치된 requirements.txt(이 디렉터리)가 필요하다.
