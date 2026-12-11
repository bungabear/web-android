# Android USB 제어 프록시

USB로 연결된 휴대폰의 화면을 조회하고 Python이나 HTTPS 요청으로 제어한다. 기본 주소는 `http://127.0.0.1:8765/`다. 누구나 첫 페이지에서 사용 안내를 읽을 수 있다. 제어 페이지에 들어가면 서버를 시작할 때 지정한 비밀번호로 로그인한다. 세션 쿠키는 마지막 사용 후 3일이 지나면 만료되고, 화면 갱신을 포함한 요청마다 만료 시각이 연장된다. 제어 페이지의 **로그아웃**을 누르면 해당 세션이 즉시 종료된다.

## 서버 실행

Windows에서 `start_proxy.bat`를 더블클릭하고 비밀번호를 입력한다. 서버를 사용하는 동안 이 창을 열어 둔다. PowerShell에서도 실행할 수 있다.

```powershell
.\start_proxy.bat
```

기본 비밀번호 입력창에서는 입력 내용이 화면과 명령 기록에 남지 않는다. 값을 직접 넘길 수도 있다. 다음 예시의 비밀번호는 교체한다.

```powershell
.\start_proxy.bat --password '여기에-내-비밀번호' --port 8765
```

휴대폰이 여러 대면 `--serial` 뒤에 사용할 ADB 일련번호를 지정한다. 서버를 종료하려면 해당 창에서 Ctrl+C를 누른다. 새 PC에서 설치할 때는 Python 가상 환경을 만들고 그 환경에서 `python -m pip install -r requirements.txt`를 실행한다.

## HTTPS 도메인 연결

기존 HTTPS 리버스 프록시가 이 PC에서 실행된다면 도메인의 요청을 `http://127.0.0.1:8765`로 전달한다. 요청 경로와 `Host`, `Cookie`, 응답의 `Set-Cookie`를 유지하고 원래 프로토콜을 `X-Forwarded-Proto: https`로 전달한다. 리버스 프록시가 다른 서버에 있다면 그 서버가 USB 연결 PC에 도달할 수 있는 터널이 필요하다. 아래는 같은 PC에서 사용하는 Caddy 설정 예시다. 도메인을 실제 주소로 바꾼다. [Caddy reverse_proxy 문서](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy)

```caddyfile
phone.example.com {
    reverse_proxy 127.0.0.1:8765
}
```

## 웹 요청으로 휴대폰 조작

브라우저에서 서버 첫 페이지의 **실시간 화면 · 명령 전송**을 누르거나 `/control`을 연다. 화면을 누르는 순간 휴대폰에도 터치가 시작된다. 누른 채 움직이면 휴대폰이 드래그 경로를 따라가고, 손을 떼면 터치가 끝난다. 같은 위치를 계속 누르면 길게 누르기가 된다. 휴대폰 입력란을 클릭한 후 키보드로 글을 쓰거나 붙여넣을 수 있다. 한글은 조합이 확정되면 전송된다. Enter·Backspace·방향키도 사용할 수 있다.

**명령 전송**에서는 동작을 선택하고 JSON 본문을 편집한 뒤 **전송**을 누른다. 기본 **WebRTC** 모드는 휴대폰에서 인코딩한 H.264 영상을 전송하고 터치와 스와이프는 같은 연결의 데이터 채널로 보낸다. **화면 전송 방식 → H.264 · HTTPS 스트림**을 선택하면 기존 HTTPS 경로를 사용한다. WebRTC 연결 실패 시 H.264 HTTPS로, 이 방식도 재생할 수 없으면 JPEG로 자동 전환된다. 화면 위에서 실제 사용 중인 방식과 표시 FPS를 확인할 수 있다. 정지 화면에서는 FPS가 낮아질 수 있다. 일시정지하거나 다른 탭으로 이동하면 수신을 멈춘다.

WebRTC 연결 협상에는 기존 HTTPS 도메인과 로그인 쿠키를 사용한다. 기본 STUN 서버는 `stun:stun.l.google.com:19302`다. 브라우저와 USB 연결 PC 사이에서 직접 연결이 어려운 네트워크에 TURN을 제공하려면, 서버를 시작하는 환경에 `ANDROID_RTC_ICE_SERVERS`를 JSON 배열로 지정한다. 예를 들어 `[{"urls":"turn:turn.example.com:3478","username":"USERNAME","credential":"CREDENTIAL"}]` 형식이다. 이 설정은 로그인한 브라우저에도 전달된다.

자동 화질은 가로·세로 약 50%에서 시작하고, 전송이 밀리면 25%로 줄어든다. **화면 전송 화질**에서 원본이나 저용량으로 고정할 수도 있다. H.264는 최대 30fps이며 저용량·표준·원본의 목표 비트레이트는 각각 0.5·1.5·4Mbps다. JPEG로 전환되면 전환 이유와 프레임당 시간이 표시된다. **잠금 대기**는 다른 기기 작업을 기다린 시간, **캡처**는 서버의 화면 획득·처리 시간이다. **왕복·전송 등**에는 네트워크, 프록시 및 브라우저 대기가 포함된다.

### 휴대폰의 실제 화면

로그인한 제어 페이지를 열거나 새로고침하면 **실제 패널 끄기**가 자동으로 적용된다. 체크를 해제하면 휴대폰 패널이 켜지고, 다시 체크하면 꺼진다. 탭을 전환하는 동안에는 선택이 유지된다. 패널을 끈 동안에도 웹 화면과 터치가 계속 작동하며, 이때 USB 연결 중에는 Android가 깨어 있도록 scrcpy의 제어 채널을 유지한다. 탭을 닫아도 마지막 패널 모드가 유지된다. [scrcpy 화면 전원 안내](https://github.com/Genymobile/scrcpy/blob/v5.0.1/doc/device.md#turn-screen-off)

체크를 풀 때 저장된 밝기가 0이면 패널을 끄기 전의 밝기를 복구한다. 이전 밝기도 0이거나 알 수 없으면 약 25%를 적용한다. 갤럭시에서는 패널 전원과 실제 백라이트를 확인한 뒤 켜짐을 표시한다.

**밝기 낮추기**는 현재 밝기와 자동 밝기 설정을 저장한 뒤 수동 밝기를 최대 12/255로 낮춘다. **밝기 복원**은 저장한 두 설정을 되돌린다. 저장값은 PC 서버를 다시 시작해도 유지된다.

현재 PC에는 패널 제어용 scrcpy 서버가 설치되어 있다. 다른 PC에 설치할 때는 프로젝트 폴더에서 다음 명령으로 공식 파일을 받는다. 서버는 실행 전에 고정된 SHA-256 해시를 확인한다.

```powershell
New-Item -Type Directory -Force .\instance | Out-Null
Invoke-WebRequest -UseBasicParsing 'https://github.com/Genymobile/scrcpy/releases/download/v5.0.1/scrcpy-server-v5.0.1' -OutFile .\instance\scrcpy-server-v5.0.1
```

원격 PC에는 HTTP 클라이언트만 있으면 된다. 아래 PowerShell 예제는 처음 한 번 로그인하고 후속 요청에 같은 쿠키를 사용한다. 외부에서는 `$base`를 연결한 HTTPS 도메인으로 바꾼다.

```powershell
$base = 'http://127.0.0.1:8765'
$secret = Read-Host '서버 비밀번호' -AsSecureString
$loginJson = @{password=[Net.NetworkCredential]::new('', $secret).Password} | ConvertTo-Json -Compress
Invoke-RestMethod "$base/login" -Method Post -SessionVariable phone -ContentType 'application/json' -Body ([Text.Encoding]::UTF8.GetBytes($loginJson))
Remove-Variable loginJson, secret
function Send-PhoneAction($action, $body) {
    $json = $body | ConvertTo-Json -Compress
    Invoke-RestMethod "$base/api/$action" -WebSession $phone -Method Post -ContentType 'application/json' -Body ([Text.Encoding]::UTF8.GetBytes($json))
}

Send-PhoneAction 'open-settings' @{}
Invoke-RestMethod "$base/api/hierarchy.xml" -WebSession $phone
```

다음 호출 중 필요한 것을 선택한다. 터치할 픽셀은 원본 크기 화면 캡처에서, 버튼 이름과 식별자는 현재 화면의 XML에서 확인한다.

```powershell
Send-PhoneAction 'click' @{text='디스플레이'}
Send-PhoneAction 'tap' @{x=300; y=640}
Send-PhoneAction 'swipe' @{x1=500; y1=1400; x2=500; y2=600}
Send-PhoneAction 'press' @{key='back'}
Send-PhoneAction 'open-settings' @{page='quick'}
```

조작 요청이 성공하면 HTTP `204`와 빈 본문을 반환한다. 결과 화면은 `GET /api/screen.png` 또는 `GET /api/hierarchy.xml`로 확인한다. 잠금 화면이 떠 있으면 설정 앱을 보려면 휴대폰에서 잠금을 풀어야 할 수 있다.

## Python에서 제어

원격 PC에는 `remote_u2.py`를 복사하고 `python -m pip install uiautomator2==3.7.1`을 실행한다. 프로젝트 PC에서는 같은 클라이언트를 `http://127.0.0.1:8765`로 테스트할 수 있다.

```python
from getpass import getpass
import remote_u2

d = remote_u2.connect("https://phone.example.com", getpass("비밀번호: "))
print(d.info)
d.screen_on()
d.open_quick_settings()
print(d.dump_hierarchy())
d.screenshot("phone.png")  # 클라이언트 PC에 저장
d.press("back")
d.close()
```

터치, 스와이프, `d(resourceId=...).click()`, `d(text=...).exists`, XPath, `send_keys()`, `app_start()`, `app_current()`를 사용할 수 있다. 소리 모드 확인에 사용한 `d.shell("dumpsys audio").output`도 지원한다. 셸 어댑터의 지원 범위는 이 오디오 상태 조회 한 가지다. 파일 전송, 앱 설치 등 ADB 관리 기능은 로컬 USB 연결을 사용한다.

## HTTP에서 제어

| 메서드 | 경로 | 결과 |
| --- | --- | --- |
| POST | `/login` | `{"password":"서버 비밀번호"}`로 로그인한다. 응답의 세션 쿠키를 저장하고 후속 응답에서 갱신한다. |
| POST | `/logout` | 현재 쿠키와 JSON 본문 `{}`를 보내 세션을 종료한다. |
| POST | `/api/tap` | `{"x":300,"y":640}` 위치를 한 번 누른다. 현재 화면 왼쪽 위가 (0, 0)이고 좌표는 정수 픽셀이다. |
| POST | `/api/pointer` | 실시간 드래그에 사용한다. 같은 로그인 세션과 32자리 소문자 16진수 `gesture` ID로 `phase`를 `down` → `move` → `up` 순서로 보낸다. 매번 원본 픽셀 `x`, `y`와 원본 크기 `size: [너비, 높이]`를 포함한다. 움직임 없이 계속 누를 때는 `hold`, 중단할 때는 `cancel`을 보낸다. 7초 동안 이벤트가 없으면 서버가 터치를 해제한다. |
| POST | `/api/display` | `{"action":"off"}`는 패널 끄기, `on`은 켜기, `dim`은 밝기 낮추기, `restore`는 밝기 복원이다. |
| POST | `/api/click` | `{"text":"디스플레이"}`처럼 버튼을 지정한다. XML의 `text`, `resource-id`, `content-desc`는 각각 JSON의 `text`, `resourceId`, `description`에 대응한다. 지정한 값에 모두 일치하는 첫 요소를 누르고, 2초 안에 찾지 못하면 `404`를 반환한다. |
| POST | `/api/press` | `{"key":"back"}`. 지원 키는 `back`, `home`, `recent`, `enter`, `delete`(백스페이스), `left`, `right`, `up`, `down`, `volume_up`, `volume_down`, `power`다. |
| POST | `/api/open-settings` | `{}`는 Android 설정 앱을 열고, `{"page":"quick"}`은 빠른 설정 패널을 연다. |
| POST | `/api/swipe` | `{"x1":500,"y1":1400,"x2":500,"y2":600}`처럼 시작점에서 끝점으로 스와이프한다. |
| POST | `/jsonrpc/0` | 기기 측 uiautomator2 JSON-RPC 요청과 응답. 본문 형식은 `application/json` |
| GET | `/api/screen.png` | 현재 화면 PNG. 선택적으로 `?display_id=0` 지정 |
| GET | `/api/video` | 로그인 쿠키로 보호되는 H.264 이벤트 스트림. `?size=small`, `medium`(기본), `full`을 지원한다. 역방향 프록시에서 `text/event-stream`을 버퍼링 없이 전달해야 한다. |
| GET | `/api/rtc/config` | 로그인한 WebRTC 클라이언트에 사용할 ICE 서버 목록을 반환한다. |
| POST | `/api/rtc/<id>` | 32자리 소문자 16진수 연결 ID에 대해 `sdp`와 `size`로 연결을 협상한다. 같은 세션에서 `{"close":true}`를 보내면 종료한다. |
| GET | `/api/frame.jpg` | 기본은 원본 JPEG. `?size=medium` 또는 `?size=small`로 축소할 수 있다. `X-Screen-Width`, `X-Screen-Height`는 터치에 쓰는 원본 좌표 크기다. |
| GET | `/api/hierarchy.xml` | UI 요소의 텍스트, 식별자, 위치를 포함한 XML |
| GET | `/api/window-size` | 화면 크기 배열 |
| GET | `/api/current-app` | 현재 앱과 액티비티 |
| GET | `/api/audio` | 오디오 상태의 `output`과 `exit_code` |
| POST | `/api/input` | JSON 예시 `{"text":"안녕하세요","clear":false}`. 포커스된 입력란에 입력 |
| POST | `/api/start-app` | JSON 예시 `{"package_name":"com.android.settings"}`. 앱 실행 |

위에서 로그인한 PowerShell 세션으로 다음 요청을 보낼 수 있다.

```powershell
Invoke-WebRequest "$base/api/screen.png" -UseBasicParsing -WebSession $phone -OutFile phone.png
Invoke-RestMethod "$base/jsonrpc/0" -WebSession $phone -Method Post -ContentType 'application/json' -Body '{"jsonrpc":"2.0","id":1,"method":"deviceInfo","params":[]}'
Invoke-RestMethod "$base/logout" -WebSession $phone -Method Post -ContentType 'application/json' -Body '{}'
```

JSON-RPC에서 `pressKey`와 `["back"]`은 뒤로 가기, `click`과 `[x,y]`는 좌표 터치다. Python API에서 쓰던 셀렉터는 클라이언트가 기기의 JSON-RPC 형식으로 변환한다. [uiautomator2 공식 문서](https://github.com/openatx/uiautomator2)
