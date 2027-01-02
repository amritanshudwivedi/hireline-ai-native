package com.hireline.adapter.db;

import java.sql.Connection;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import java.time.Duration;

import javax.sql.DataSource;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import com.hireline.core.port.RunningCopies;

import jakarta.annotation.PostConstruct;

/**
 * Each copy shares one Postgres advisory lock for as long as it runs, so a copy that can have the lock for itself is the
 * only one. Postgres frees the lock when the connection ends, a crash included.
 *
 * <p>The connection comes from the app's pool and is never given back. It ends when the pool closes, which is when this
 * copy can't save anything any more: until then no other copy takes over its work.
 */
@Component
class PostgresRunningCopies implements RunningCopies {

    private static final Logger log = LoggerFactory.getLogger(PostgresRunningCopies.class);

    /** Any number that nothing else in this database locks. */
    private static final long LOCK = 4_473_547_301L;

    private final DataSource database;
    private final long settleSeconds;
    private Connection connection;

    PostgresRunningCopies(DataSource database, @Value("${hireline.work.database-settles-in:30s}") Duration settlesIn) {
        this.database = database;
        this.settleSeconds = settlesIn.toSeconds();
    }

    /** Before the web server and the scheduled jobs start, so a copy never works unseen. */
    @PostConstruct
    synchronized void join() throws SQLException {
        connection = database.getConnection();
        try (Statement sql = connection.createStatement()) {
            // A server that vanishes without closing its connection is noticed within 30 seconds, not two hours.
            sql.execute("SET tcp_keepalives_idle = 10; SET tcp_keepalives_interval = 5; SET tcp_keepalives_count = 4");
            sql.execute("SELECT pg_advisory_lock_shared(" + LOCK + ")");
        } catch (SQLException e) {
            leave();
            throw e;
        }
    }

    @Override
    public synchronized boolean ifAlone(Runnable action) {
        try {
            if (connection == null) {
                join();
            }
            // A restart of Postgres frees every copy's lock. Each takes it again within seconds, so give them time.
            if (!ask("SELECT now() - pg_postmaster_start_time() >= make_interval(secs => " + settleSeconds + ")")
                    || !ask("SELECT pg_try_advisory_lock(" + LOCK + ")")) {
                return false;
            }
        } catch (SQLException e) {
            log.warn("Could not ask the database for other copies of the app: {}", e.getMessage());
            leave();
            return false;
        }
        try {
            action.run();
            return true;
        } finally {
            try {
                ask("SELECT pg_advisory_unlock(" + LOCK + ")"); // the shared one stays
            } catch (SQLException e) {
                leave();
            }
        }
    }

    private boolean ask(String question) throws SQLException {
        try (Statement sql = connection.createStatement(); ResultSet answer = sql.executeQuery(question)) {
            return answer.next() && answer.getBoolean(1);
        }
    }

    /** Ends the connection for real: back in the pool it would keep the lock. */
    private void leave() {
        try (Connection ended = connection) {
            if (ended != null) {
                ended.abort(Runnable::run);
            }
        } catch (SQLException e) {
            log.debug("The connection had already ended: {}", e.getMessage());
        } finally {
            connection = null;
        }
    }
}
