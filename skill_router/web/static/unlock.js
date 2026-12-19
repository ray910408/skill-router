const token = location.hash.slice(1);
history.replaceState(null, "", "/");

try {
  if (token) {
    const response = await fetch("/api/session", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token }),
    });
    if (!response.ok) throw new Error();
    const { csrf } = await response.json();
    sessionStorage.setItem("sr.csrf", csrf);
    sessionStorage.removeItem("sr.context");
  }
  if (!sessionStorage.getItem("sr.csrf")) throw new Error();
  location.replace("/library");
} catch {
  document.getElementById("title").textContent = "無法使用這個連結";
  document.getElementById("status").textContent =
    "請回到已授權的分頁，或重新啟動 skill-router dashboard 取得新的一次性連結。";
}
