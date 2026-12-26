package exemplo.cobranca;

import exemplo.cobranca.contrato.CreditoGrpc;
import exemplo.cobranca.contrato.Pedido;
import exemplo.cobranca.contrato.Resposta;
import io.grpc.stub.StreamObserver;

public class CreditoService extends CreditoGrpc.CreditoImplBase {
    @Override
    public void consultar(Pedido pedido, StreamObserver<Resposta> saida) {
        saida.onNext(Resposta.newBuilder().setAprovado(true).build());
        saida.onCompleted();
    }
}
