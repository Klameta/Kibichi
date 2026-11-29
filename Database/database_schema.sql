--
-- PostgreSQL database dump
--

\restrict eayGiYtNzh9ugJj2NNm2hC3oq6xsnKWmuzerJalDDoiRkd1oM2XnLPDxTC3T0m2

-- Dumped from database version 16.16
-- Dumped by pg_dump version 16.16

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

--
-- Name: pgcrypto; Type: EXTENSION; Schema: -; Owner: -
--

CREATE EXTENSION IF NOT EXISTS pgcrypto WITH SCHEMA public;


--
-- Name: EXTENSION pgcrypto; Type: COMMENT; Schema: -; Owner: -
--

COMMENT ON EXTENSION pgcrypto IS 'cryptographic functions';


--
-- Name: postgis; Type: EXTENSION; Schema: -; Owner: -
--

CREATE EXTENSION IF NOT EXISTS postgis WITH SCHEMA public;


--
-- Name: EXTENSION postgis; Type: COMMENT; Schema: -; Owner: -
--

COMMENT ON EXTENSION postgis IS 'PostGIS geometry and geography spatial types and functions';


SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: audit_events; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.audit_events (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    event_type character varying(100) NOT NULL,
    actor_type character varying(40) NOT NULL,
    actor_id character varying(160),
    call_id uuid,
    occurred_at timestamp with time zone DEFAULT now() NOT NULL,
    payload jsonb DEFAULT '{}'::jsonb NOT NULL,
    previous_hash character(64),
    event_hash character(64) NOT NULL,
    CONSTRAINT audit_events_actor_type_check CHECK (((actor_type)::text = ANY ((ARRAY['citizen'::character varying, 'operator'::character varying, 'supervisor'::character varying, 'admin'::character varying, 'worker'::character varying, 'system'::character varying])::text[])))
);


--
-- Name: calls; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.calls (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    received_at timestamp with time zone DEFAULT now() NOT NULL,
    incident_category character varying(80),
    dispatch_status character varying(50) DEFAULT 'open'::character varying NOT NULL,
    priority character varying(50),
    assigned_operator_id uuid,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    closed_at timestamp with time zone,
    caller_name character varying(255),
    caller_phone character varying(30)
);


--
-- Name: evidence; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.evidence (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    call_id uuid NOT NULL,
    evidence_type character varying(30) NOT NULL,
    storage_reference text NOT NULL,
    content_sha256 character(64),
    content_type character varying(120),
    file_size_bytes bigint,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT evidence_evidence_type_check CHECK (((evidence_type)::text = ANY ((ARRAY['photo'::character varying, 'audio'::character varying, 'video'::character varying, 'document'::character varying, 'transcript'::character varying, 'other'::character varying])::text[]))),
    CONSTRAINT evidence_file_size_bytes_check CHECK (((file_size_bytes IS NULL) OR (file_size_bytes >= 0)))
);


--
-- Name: locations; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.locations (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    call_id uuid NOT NULL,
    location_source character varying(30) NOT NULL,
    point public.geography(Point,4326),
    accuracy_meters double precision,
    observed_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT locations_accuracy_meters_check CHECK (((accuracy_meters IS NULL) OR (accuracy_meters >= (0)::double precision))),
    CONSTRAINT locations_location_source_check CHECK (((location_source)::text = ANY ((ARRAY['gps'::character varying, 'cell_sector'::character varying, 'operator_entered'::character varying, 'derived'::character varying])::text[])))
);


--
-- Name: operators; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.operators (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    username character varying(100) NOT NULL,
    display_name character varying(160) NOT NULL,
    role character varying(40) NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    password_hash character varying(255),
    password_changed_at timestamp with time zone,
    last_login_at timestamp with time zone,
    CONSTRAINT operators_role_check CHECK (((role)::text = ANY ((ARRAY['dispatcher'::character varying, 'admin'::character varying])::text[])))
);


--
-- Name: scores; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.scores (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    call_id uuid NOT NULL,
    score_value double precision,
    score_label character varying(40),
    scorer_type character varying(30) DEFAULT 'rules'::character varying NOT NULL,
    model_version character varying(100),
    reasons jsonb DEFAULT '[]'::jsonb NOT NULL,
    input_snapshot jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT scores_scorer_type_check CHECK (((scorer_type)::text = ANY ((ARRAY['rules'::character varying, 'ml'::character varying, 'human_assisted'::character varying])::text[])))
);


--
-- Name: transcripts; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.transcripts (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    call_id uuid NOT NULL,
    evidence_id uuid,
    transcript_text text NOT NULL,
    language_code character varying(20),
    provider character varying(100),
    model_version character varying(100),
    confidence double precision,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT transcripts_confidence_check CHECK (((confidence IS NULL) OR ((confidence >= (0)::double precision) AND (confidence <= (1)::double precision))))
);


--
-- Name: audit_events audit_events_event_hash_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.audit_events
    ADD CONSTRAINT audit_events_event_hash_key UNIQUE (event_hash);


--
-- Name: audit_events audit_events_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.audit_events
    ADD CONSTRAINT audit_events_pkey PRIMARY KEY (id);


--
-- Name: evidence evidence_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.evidence
    ADD CONSTRAINT evidence_pkey PRIMARY KEY (id);


--
-- Name: locations locations_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.locations
    ADD CONSTRAINT locations_pkey PRIMARY KEY (id);


--
-- Name: operators operators_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operators
    ADD CONSTRAINT operators_pkey PRIMARY KEY (id);


--
-- Name: operators operators_username_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.operators
    ADD CONSTRAINT operators_username_key UNIQUE (username);


--
-- Name: scores scores_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.scores
    ADD CONSTRAINT scores_pkey PRIMARY KEY (id);


--
-- Name: calls signals_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.calls
    ADD CONSTRAINT signals_pkey PRIMARY KEY (id);


--
-- Name: transcripts transcripts_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transcripts
    ADD CONSTRAINT transcripts_pkey PRIMARY KEY (id);


--
-- Name: ix_calls_assigned_operator; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_calls_assigned_operator ON public.calls USING btree (assigned_operator_id);


--
-- Name: ix_calls_dispatch_status; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_calls_dispatch_status ON public.calls USING btree (dispatch_status);


--
-- Name: ix_calls_priority; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_calls_priority ON public.calls USING btree (priority);


--
-- Name: ix_evidence_signal_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_evidence_signal_id ON public.evidence USING btree (call_id);


--
-- Name: ix_locations_point; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_locations_point ON public.locations USING gist (point);


--
-- Name: ix_locations_signal_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_locations_signal_id ON public.locations USING btree (call_id);


--
-- Name: ix_scores_signal_created; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_scores_signal_created ON public.scores USING btree (call_id, created_at DESC);


--
-- Name: ix_signals_received_at; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_signals_received_at ON public.calls USING btree (received_at DESC);


--
-- Name: ix_transcripts_signal_id; Type: INDEX; Schema: public; Owner: -
--

CREATE INDEX ix_transcripts_signal_id ON public.transcripts USING btree (call_id);


--
-- Name: audit_events audit_events_signal_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.audit_events
    ADD CONSTRAINT audit_events_signal_id_fkey FOREIGN KEY (call_id) REFERENCES public.calls(id) ON DELETE RESTRICT;


--
-- Name: calls calls_assigned_operator_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.calls
    ADD CONSTRAINT calls_assigned_operator_id_fkey FOREIGN KEY (assigned_operator_id) REFERENCES public.operators(id);


--
-- Name: evidence evidence_signal_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.evidence
    ADD CONSTRAINT evidence_signal_id_fkey FOREIGN KEY (call_id) REFERENCES public.calls(id) ON DELETE RESTRICT;


--
-- Name: locations locations_signal_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.locations
    ADD CONSTRAINT locations_signal_id_fkey FOREIGN KEY (call_id) REFERENCES public.calls(id) ON DELETE RESTRICT;


--
-- Name: scores scores_signal_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.scores
    ADD CONSTRAINT scores_signal_id_fkey FOREIGN KEY (call_id) REFERENCES public.calls(id) ON DELETE RESTRICT;


--
-- Name: transcripts transcripts_evidence_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transcripts
    ADD CONSTRAINT transcripts_evidence_id_fkey FOREIGN KEY (evidence_id) REFERENCES public.evidence(id) ON DELETE RESTRICT;


--
-- Name: transcripts transcripts_signal_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.transcripts
    ADD CONSTRAINT transcripts_signal_id_fkey FOREIGN KEY (call_id) REFERENCES public.calls(id) ON DELETE RESTRICT;


--
-- PostgreSQL database dump complete
--

\unrestrict eayGiYtNzh9ugJj2NNm2hC3oq6xsnKWmuzerJalDDoiRkd1oM2XnLPDxTC3T0m2

