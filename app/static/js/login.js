// Anmeldung der Online-Version. Mit Einmal-Link (/login#<token>/<name>): Passwort festlegen statt anmelden.
// Das Token steht hinter #, damit es nie an den Server-Log oder andere Seiten geht.
import { $, api } from "./core.js";

const form = $("#login");
const [token, name] = location.hash.slice(1).split("/");

if (token) {
  $("#login-title").textContent = "Willkommen";
  $("#login-hint").hidden = false;
  if (name) {  // nur zur Anzeige und für den Passwort-Manager; das Konto bestimmt allein das Token
    form.elements.name.value = name;
    form.elements.name.readOnly = true;
  } else $("#login-name").remove();
  $("#btn-login").textContent = "Passwort festlegen";
  form.password.autocomplete = "new-password";
  form.password.minLength = 10;
}

form.onsubmit = async (e) => {
  e.preventDefault();
  const error = $("#login-error");
  error.hidden = true;
  $("#btn-login").disabled = true;
  const password = form.password.value;
  try {
    if (token) await api("/api/password", { method: "POST", body: { token, password } });
    else await api("/api/login", { method: "POST", body: { name: form.elements.name.value, password } });
    location.replace("/");
  } catch (err) {
    error.textContent = err.message;
    error.hidden = false;
    $("#btn-login").disabled = false;
  }
};
