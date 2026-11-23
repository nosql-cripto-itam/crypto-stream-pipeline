# Imagen propia: Cassandra 5.0.9 con autenticación y autorización activas.
# El entrypoint oficial edita cassandra.yaml, por eso se modifica en la imagen y no se monta.
# La etiqueta local `cassandra:5.0` resuelve a 5.0.9 (verificado con la lista de JARs de la imagen).
FROM cassandra:5.0
RUN sed -i \
      -e 's/^authenticator: AllowAllAuthenticator/authenticator: PasswordAuthenticator/' \
      -e 's/^authorizer: AllowAllAuthorizer/authorizer: CassandraAuthorizer/' \
      /etc/cassandra/cassandra.yaml \
 && grep -q '^authenticator: PasswordAuthenticator' /etc/cassandra/cassandra.yaml \
 && grep -q '^authorizer: CassandraAuthorizer' /etc/cassandra/cassandra.yaml
COPY cb-entrypoint.sh /usr/local/bin/cb-entrypoint.sh
ENTRYPOINT ["/usr/local/bin/cb-entrypoint.sh"]
CMD ["cassandra", "-f"]
