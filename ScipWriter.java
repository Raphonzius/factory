package org.scip_code.scip_java.aggregator;

import java.io.BufferedOutputStream;
import java.io.IOException;
import java.io.OutputStream;
import java.nio.file.Files;
import org.scip_code.scip.Index;

/** Toma o lugar da classe do scip-java 0.14.2, que cria o arquivo com permissões do Unix e falha no Windows. */
public class ScipWriter implements AutoCloseable {
  private final OutputStream output;
  private final ScipAggregatorOptions options;

  public ScipWriter(ScipAggregatorOptions options) throws IOException {
    this.output = new BufferedOutputStream(Files.newOutputStream(options.output()));
    this.options = options;
  }

  public synchronized void emitTyped(Index index) {
    try {
      index.writeTo(output);
    } catch (IOException e) {
      options.reporter().error(e);
    }
  }

  public void build() throws IOException {
    close();
  }

  @Override
  public void close() throws IOException {
    output.close();
  }

  public synchronized void flush() {
    try {
      output.flush();
    } catch (IOException e) {
      options.reporter().error(e);
    }
  }
}
