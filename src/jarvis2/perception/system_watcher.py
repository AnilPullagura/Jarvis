import asyncio
import time
import psutil
import os

class SystemWatcher:
    """
    System Event Watcher for Jarvis 2.0.
    Monitors system vitals (CPU, Memory, Battery) and proactively warns the user
    if the system experiences heavy strain, satisfying the master contract requirement.
    """
    def __init__(self, event_bus):
        self.bus = event_bus
        self._running = False
        self.last_cpu_warning = 0.0
        self.last_mem_warning = 0.0

    async def start(self):
        self._running = True
        # Initialize psutil cpu percent
        psutil.cpu_percent(interval=None)
        asyncio.create_task(self._process_loop())
        print("DEBUG [SystemWatcher]: Initialized.")

    async def _process_loop(self):
        process = psutil.Process(os.getpid())
        last_mem = process.memory_info().rss
        
        while self._running:
            # 1. CPU Load Polling
            # Returns the average CPU usage over the last loop sleep interval
            cpu_load = psutil.cpu_percent(interval=None)
            
            # 2. Battery info
            battery = psutil.sensors_battery()
            battery_pct = battery.percent if battery else 100.0
            is_charging = battery.power_plugged if battery else True
            
            # 3. Proactive Warnings
            now = time.time()
            
            # Proactive CPU Warning (Cooldown: 5 minutes)
            if cpu_load > 85.0 and (now - self.last_cpu_warning > 300):
                print(f"WARNING [SystemWatcher]: High CPU Load detected: {cpu_load}%")
                await self.bus.emit(self._create_event("SPEAK", payload={
                    "message": "System load is high. Consider closing background apps."
                }, priority=90))
                self.last_cpu_warning = now

            # Memory Growth Watchdog (Cooldown: 5 minutes)
            current_mem = process.memory_info().rss
            growth = current_mem - last_mem
            if growth > 200 * 1024 * 1024: # 200MB growth spike
                last_mem = current_mem # reset base memory level
                
                if (now - self.last_mem_warning > 300):
                    print(f"WARNING [SystemWatcher]: Rapid memory growth detected: {growth / (1024*1024):.1f} MB")
                    await self.bus.emit(self._create_event("SPEAK", payload={
                        "message": "I am detecting significant memory usage. You may want to restart my core."
                    }, priority=90))
                    self.last_mem_warning = now
            
            await self.bus.emit(self._create_event("SYSTEM_HEALTH", payload={
                "cpu_load": cpu_load,
                "battery": battery_pct,
                "is_charging": is_charging,
                "memory_mb": current_mem / (1024 * 1024)
            }, priority=20))
            
            # Poll every 5 seconds to catch spikes and provide accurate cpu_percent readings
            await asyncio.sleep(5)

    def _create_event(self, event_type, payload=None, priority=20):
        from jarvis2.core.event_bus import Event
        return Event(type=event_type, source="system_watcher", payload=payload or {}, priority=priority)
