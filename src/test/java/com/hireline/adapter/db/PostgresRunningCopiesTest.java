package com.hireline.adapter.db;

import static org.assertj.core.api.Assertions.assertThat;

import java.sql.SQLException;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.TimeUnit;

import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.testcontainers.containers.PostgreSQLContainer;

import com.zaxxer.hikari.HikariDataSource;

class PostgresRunningCopiesTest {

    private static final PostgreSQLContainer<?> POSTGRES = new PostgreSQLContainer<>("postgres:16");

    private final List<HikariDataSource> pools = new ArrayList<>();

    @BeforeAll
    static void startPostgres() {
        POSTGRES.start();
    }

    @AfterAll
    static void stopPostgres() {
        POSTGRES.stop();
    }

    @AfterEach
    void closePools() {
        pools.forEach(HikariDataSource::close);
    }

    @Test
    void aCopyIsAloneUntilAnotherStartsAndAgainOnceThatOneIsGone() throws SQLException {
        HikariDataSource firstPool = pool();
        PostgresRunningCopies first = copy(firstPool);
        assertThat(alone(first)).isTrue();
        assertThat(alone(first)).as("asking changes nothing").isTrue();

        HikariDataSource secondPool = pool();
        PostgresRunningCopies second = copy(secondPool);
        assertThat(alone(first)).isFalse();
        assertThat(alone(second)).isFalse();

        firstPool.close(); // what ends a copy, and all a crash leaves of one
        assertThat(alone(second)).isTrue();
    }

    @Test
    void aCopyThatStartsWaitsForTheActionOfTheOneThatIsAlone() throws Exception {
        PostgresRunningCopies first = copy(pool());
        HikariDataSource secondPool = pool();
        List<CompletableFuture<PostgresRunningCopies>> started = new ArrayList<>();
        first.ifAlone(() -> {
            started.add(CompletableFuture.supplyAsync(() -> copy(secondPool)));
            assertThat(started.getFirst()).failsWithin(Duration.ofMillis(500));
        });
        started.getFirst().get(10, TimeUnit.SECONDS);
        assertThat(alone(first)).isFalse();
    }

    @Test
    void aCopyWhoseConnectionBreaksIsSeenAgain() throws SQLException {
        HikariDataSource firstPool = pool();
        PostgresRunningCopies first = copy(firstPool);
        PostgresRunningCopies second = copy(pool());
        JdbcClient.create(firstPool).sql("""
                SELECT pg_terminate_backend(pid) FROM pg_locks WHERE locktype = 'advisory'
                """).query(Boolean.class).list();

        assertThat(alone(first)).as("it only notices").isFalse();
        assertThat(alone(second)).as("it only notices").isFalse();
        alone(first); // back
        alone(second); // back
        assertThat(alone(first)).isFalse();
        assertThat(alone(second)).isFalse();
    }

    /** A restart of Postgres frees all locks, so for a while a missing lock doesn't mean a missing copy. */
    @Test
    void nobodyIsAloneWhilePostgresHasJustStarted() throws SQLException {
        PostgresRunningCopies copy = new PostgresRunningCopies(pool(), Duration.ofHours(1));
        copy.join();
        assertThat(alone(copy)).isFalse();
    }

    private static boolean alone(PostgresRunningCopies copy) {
        boolean[] ran = {false};
        boolean alone = copy.ifAlone(() -> ran[0] = true);
        assertThat(ran[0]).isEqualTo(alone);
        return alone;
    }

    private static PostgresRunningCopies copy(HikariDataSource pool) {
        PostgresRunningCopies copy = new PostgresRunningCopies(pool, Duration.ZERO);
        try {
            copy.join();
        } catch (SQLException e) {
            throw new IllegalStateException(e);
        }
        return copy;
    }

    private HikariDataSource pool() {
        HikariDataSource pool = new HikariDataSource();
        pool.setJdbcUrl(POSTGRES.getJdbcUrl());
        pool.setUsername(POSTGRES.getUsername());
        pool.setPassword(POSTGRES.getPassword());
        pool.setMaximumPoolSize(2);
        pools.add(pool);
        return pool;
    }
}
