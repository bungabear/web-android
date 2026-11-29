# USB로 연결한 Android 휴대폰 제어

이 프로젝트에서는 PowerShell에서 `.\.venv\Scripts\python.exe`로 `uiautomator2`를 실행한다. ADB는 `.\.venv\Lib\site-packages\adbutils\binaries\adb.exe`에 있다.

```powershell
& .\.venv\Lib\site-packages\adbutils\binaries\adb.exe devices -l
& .\.venv\Scripts\python.exe -c "import uiautomator2 as u2; d = u2.connect(); print(d.info)"
```

휴대폰 한 대가 `device` 상태일 때 위 예제로 연결한다. 여러 대가 연결되어 있으면 대상 기기의 일련번호를 `u2.connect(serial)`에 전달한다. `unauthorized`이면 휴대폰 화면에서 이 PC의 USB 디버깅 요청을 허용해야 한다.

화면 구조는 `d.dump_hierarchy()`, 화면 캡처는 `d.screenshot()`으로 읽는다. 사용자가 요청한 항목을 누를 때는 화면에서 확인한 `resourceId`, `text`, `description`을 사용하고, 조작 후 바뀐 화면을 확인한다.
