package exemplo.pedidos;

import org.springframework.web.service.annotation.HttpExchange;

public interface LoteClient {
    String ENVIO = "POST";

    @HttpExchange(method = "POST", url = "/api/cobrancas/lote")
    void enviar();

    @HttpExchange(method = ENVIO, url = "/api/cobrancas/lote")
    void reenviar();

    @HttpExchange(url = "/api/cobrancas/lote")
    void semVerbo();
}
