"use strict";

const form = document.getElementById("login");
form.addEventListener("submit", async event => {
  event.preventDefault();
  const button = form.querySelector("button");
  const field = document.getElementById("password");
  const error = document.getElementById("error");
  button.disabled = true;
  error.textContent = "";
  try {
    const response = await fetch(form.action, {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({password: field.value})
    });
    if (!response.ok) {
      error.textContent = response.status === 401 ? "비밀번호를 확인해 주세요." : "로그인 실패 (HTTP " + response.status + ")";
      field.select();
      return;
    }
    field.value = "";
    location.replace(form.dataset.destination);
  } catch {
    error.textContent = "서버에 연결할 수 없습니다.";
  } finally {
    button.disabled = false;
  }
});
