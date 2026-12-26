package exemplo.cobranca;

import org.springframework.kafka.annotation.KafkaListener;

public class Consumidor {
    private static final String PAGO = "pedido-pago";

    @KafkaListener(topics = "${fila.criado}", groupId = "cobranca")
    public void criado(String id) {
    }

    @KafkaListener(topics = {PAGO, "pedido-estornado"})
    public void encerrado(String id) {
    }

    @KafkaListener(topics = "#{'${fila.cancelado:pedido-cancelado}'.split(',')}")
    public void cancelado(String id) {
    }

    @KafkaListener(topics = "pedido-criado-dlt")
    public void falhas(String id) {
    }

    @KafkaListener(topicPattern = "auditoria-.*")
    public void auditoria(String id) {
    }

    // @KafkaListener(topics = "pedido-criado")
    public void desligado(String id) {
    }

    @KafkaListener(topics = {
        FATURADO, /* nota, fiscal */
        "pedido" +
            ENVIADO
    })
    public void variasLinhas(String id) {
    }

    @KafkaListener(topics = "#{'${fila.entrega}'.split(',')}")
    public void separados(String id) {
    }

    @KafkaListener(topics = "#{'${fila.entrega}'.split('e')}")
    public void separadorEstranho(String id) {
    }

    private static final String FATURADO = "pedido-faturado";
    private static final String ENVIADO = "-enviado";
}
