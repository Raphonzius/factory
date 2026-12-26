package exemplo.pedidos;

import org.apache.kafka.clients.producer.ProducerRecord;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.kafka.core.KafkaTemplate;

public class Publicador {
    private static final String BASE = "pedido";
    private static final String ESTORNO = BASE + "-estornado";
    private final KafkaTemplate<String, String> kafka;
    private final String cancelado;
    @Value("${topicos.criado}")
    private String criado;
    @Value("${topicos.ambiente}")
    private String ambiente;

    public Publicador(KafkaTemplate<String, String> kafka, @Value("${topicos.cancelado}") String cancelado) {
        this.kafka = kafka;
        this.cancelado = cancelado;
    }

    public void criado(String id) {
        kafka.send(criado, id, "a, (b)");
    }

    public void cancelado(String id) {
        kafka.send(cancelado, id);
    }

    public void pago(String id) {
        kafka.send(new ProducerRecord<>(Topicos.PAGO, id));
    }

    public void estornado(String id) {
        kafka
            .send(ESTORNO, id);
    }

    public void escondido(String id) {
        kafka.send(ambiente, id);
    }

    public void emTempoDeExecucao(String topico) {
        // kafka.send("pedido-criado", "comentado");
        kafka.send(topico, "x");
    }

    public void mesmoNomeDoCampo(String criado) {
        kafka.send(criado, "x");
    }

    private String mutavel = "pedido-criado";

    public void trocado(String id) {
        mutavel = id;
        kafka.send(mutavel, id);
    }

    public void faturado(String id) {
        kafka.send(Topicos.FATURADO, id);
    }

    public void enviado(String id) {
        kafka.send("pedido-enviado", id);
    }

    public void entregue(String id) {
        kafka.send("pedido-entregue", id);
    }
}
