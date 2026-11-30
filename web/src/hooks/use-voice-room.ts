"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { RefObject } from "react";
import {
  ConnectionState,
  Room,
  RoomEvent,
  Track,
  type RemoteTrack,
} from "livekit-client";

import { createVoiceToken } from "@/lib/api";
import type { RelayCoreRoomEvent } from "@/lib/types";

export type VoiceConnectionStatus =
  | "idle"
  | "connecting"
  | "connected"
  | "disconnecting"
  | "error";

export interface UseVoiceRoomResult {
  status: VoiceConnectionStatus;
  error: string | null;
  activeAgent: string | null;
  events: RelayCoreRoomEvent[];
  start(customerId: string): Promise<string>;
  stop(): Promise<void>;
  audioMountRef: RefObject<HTMLDivElement | null>;
}

const VALID_EVENT_TYPES = new Set([
  "agent_state",
  "transcript",
  "handoff",
  "tool_status",
]);

function parseRoomEvent(payload: Uint8Array): RelayCoreRoomEvent | null {
  try {
    const decoded = new TextDecoder().decode(payload);
    const parsed = JSON.parse(decoded) as Record<string, unknown>;
    if (
      typeof parsed !== "object" ||
      parsed === null ||
      typeof parsed.type !== "string" ||
      !VALID_EVENT_TYPES.has(parsed.type) ||
      typeof parsed.call_id !== "string" ||
      typeof parsed.occurred_at !== "string"
    ) {
      return null;
    }
    return parsed as RelayCoreRoomEvent;
  } catch {
    return null;
  }
}

export function useVoiceRoom(): UseVoiceRoomResult {
  const [status, setStatus] = useState<VoiceConnectionStatus>("idle");
  const [error, setError] = useState<string | null>(null);
  const [activeAgent, setActiveAgent] = useState<string | null>(null);
  const [events, setEvents] = useState<RelayCoreRoomEvent[]>([]);

  const roomRef = useRef<Room | null>(null);
  const audioMountRef = useRef<HTMLDivElement | null>(null);
  const attachedElementsRef = useRef<Set<HTMLMediaElement>>(new Set());
  const aliveRef = useRef<boolean>(true);

  const clearAttachedAudio = useCallback(() => {
    for (const el of attachedElementsRef.current) {
      el.pause();
      el.srcObject = null;
      el.remove();
    }
    attachedElementsRef.current.clear();
  }, []);

  const teardownRoom = useCallback(async () => {
    const room = roomRef.current;
    roomRef.current = null;
    if (room) {
      try {
        await room.localParticipant.setMicrophoneEnabled(false);
      } catch {
        // Ignore microphone teardown errors during disconnect
      }
      try {
        await room.disconnect();
      } catch {
        // Ignore disconnect errors
      }
    }
    clearAttachedAudio();
  }, [clearAttachedAudio]);

  useEffect(() => {
    aliveRef.current = true;
    return () => {
      aliveRef.current = false;
      void teardownRoom();
    };
  }, [teardownRoom]);

  const start = useCallback(
    async (customerId: string): Promise<string> => {
      if (aliveRef.current) {
        setStatus("connecting");
        setError(null);
        setEvents([]);
        setActiveAgent("triage");
      }

      try {
        const tokenResponse = await createVoiceToken({ customer_id: customerId });
        const room = new Room({
          adaptiveStream: true,
          dynacast: true,
        });
        roomRef.current = room;

        room.on(RoomEvent.DataReceived, (payload: Uint8Array) => {
          const roomEvent = parseRoomEvent(payload);
          if (!roomEvent || !aliveRef.current) {
            return;
          }
          if (roomEvent.type === "agent_state") {
            setActiveAgent(roomEvent.agent);
          }
          setEvents((prev) => [...prev.slice(-99), roomEvent]);
        });

        room.on(RoomEvent.TrackSubscribed, (track: RemoteTrack) => {
          if (track.kind !== Track.Kind.Audio) {
            return;
          }
          const element = track.attach();
          element.autoplay = true;
          if ("playsInline" in element) {
            (element as HTMLMediaElement & { playsInline: boolean }).playsInline = true;
          }
          if (audioMountRef.current) {
            audioMountRef.current.appendChild(element);
            attachedElementsRef.current.add(element);
          }
        });

        room.on(RoomEvent.TrackUnsubscribed, (track: RemoteTrack) => {
          const detached = track.detach();
          for (const el of detached) {
            attachedElementsRef.current.delete(el);
            el.remove();
          }
        });

        room.on(RoomEvent.ConnectionStateChanged, (state: ConnectionState) => {
          if (!aliveRef.current) {
            return;
          }
          if (state === ConnectionState.Connected) {
            setStatus("connected");
          } else if (state === ConnectionState.Reconnecting) {
            setStatus("connecting");
          }
        });

        room.on(RoomEvent.Disconnected, () => {
          clearAttachedAudio();
          if (aliveRef.current) {
            setStatus("idle");
            setActiveAgent(null);
          }
        });

        await room.connect(tokenResponse.livekit_url, tokenResponse.participant_token);
        await room.localParticipant.setMicrophoneEnabled(true);

        if (aliveRef.current) {
          setStatus("connected");
        }
        return tokenResponse.call_id;
      } catch {
        await teardownRoom();
        if (aliveRef.current) {
          setStatus("error");
          setError("Unable to start voice session. Check microphone access and backend status.");
        }
        throw new Error("Voice session start failed");
      }
    },
    [clearAttachedAudio, teardownRoom]
  );

  const stop = useCallback(async (): Promise<void> => {
    if (aliveRef.current) {
      setStatus("disconnecting");
    }
    await teardownRoom();
    if (aliveRef.current) {
      setStatus("idle");
      setActiveAgent(null);
    }
  }, [teardownRoom]);

  return {
    status,
    error,
    activeAgent,
    events,
    start,
    stop,
    audioMountRef,
  };
}
