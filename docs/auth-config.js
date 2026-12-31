/* Configuracao do servidor de login opcional do Legere Bot (pasta auth-server/).
 *
 *  - apiBase vazio ("") => site 100% estatico: o login usa PKCE direto no navegador
 *    e os registros (login, servidores, autorizacoes, verify_key) ficam apenas no
 *    localStorage deste navegador.
 *  - apiBase preenchido => o login passa pelo servidor (state + PKCE + client_secret
 *    no servidor), que guarda os registros e os envia automaticamente ao painel
 *    administrativo. Use a URL publica do servidor, sem barra no final.
 *
 * Ex.: apiBase: "https://legere-auth.exemplo.com"
 *
 * NUNCA coloque Client Secret neste arquivo: ele e publico (GitHub Pages).
 * Veja auth-server/README.md para publicar o servidor.
 */
window.LEGERE_AUTH_CONFIG = Object.freeze({
  apiBase: "https://legere-auth.wispbyte.app"
});
