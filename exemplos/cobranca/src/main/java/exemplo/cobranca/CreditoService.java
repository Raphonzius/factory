package exemplo.cobranca;

import exemplo.credito.CreditoGrpc;
import exemplo.credito.Pedido;
import exemplo.credito.Resposta;
import io.grpc.stub.StreamObserver;

public class CreditoService extends CreditoGrpc.CreditoImplBase {
    @Override
    public void consultar(Pedido pedido, StreamObserver<Resposta> saida) {
        saida.onNext(Resposta.newBuilder().setAprovado(true).build());
        saida.onCompleted();
    }
}
