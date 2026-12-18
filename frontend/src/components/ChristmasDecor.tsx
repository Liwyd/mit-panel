import { useEffect, useRef } from 'react'
import '@/styles/christmas.css'

type Flake = {
    x: number
    y: number
    radius: number
    speed: number
    drift: number
    phase: number
    angle: number
    spin: number
    opacity: number
    sprite: number
}

const random = (min: number, max: number) => min + Math.random() * (max - min)
const FRAME_INTERVAL = 1000 / 30

// Paint a few soft-edged, irregular flakes once. Frames only copy these sprites.
function makeFlakes(dark: boolean) {
    return Array.from({ length: 5 }, (_, variant) => {
        const sprite = document.createElement('canvas')
        sprite.width = sprite.height = 40
        const ctx = sprite.getContext('2d')
        if (!ctx) return sprite
        const glow = ctx.createRadialGradient(20, 20, 1, 20, 20, 19)
        glow.addColorStop(0, dark ? '#fff' : '#f7ffff')
        glow.addColorStop(0.42, dark ? 'rgba(238,250,255,.92)' : 'rgba(126,172,184,.85)')
        glow.addColorStop(1, 'rgba(180,216,225,0)')
        ctx.fillStyle = glow
        ctx.fillRect(0, 0, 40, 40)
        ctx.beginPath()
        for (let i = 0; i < 9; i++) {
            const angle = (i / 9) * Math.PI * 2
            const r = 6 + 2 * Math.sin(i * 2.7 + variant)
            const x = 20 + Math.cos(angle) * r
            const y = 20 + Math.sin(angle) * r
            if (i === 0) ctx.moveTo(x, y)
            else ctx.lineTo(x, y)
        }
        ctx.closePath()
        ctx.fillStyle = dark ? '#f5fcff' : '#d8edf0'
        ctx.fill()
        return sprite
    })
}

/** Decorative snow, mounted inside the panel or login stacking context. */
export function ChristmasDecor({ variant }: { variant: 'panel' | 'login' }) {
    const canvasRef = useRef<HTMLCanvasElement>(null)

    useEffect(() => {
        const canvas = canvasRef.current
        if (!canvas) return
        const ctx = canvas.getContext('2d')
        if (!ctx) return
        const motion = window.matchMedia('(prefers-reduced-motion: reduce)')
        const scheme = window.matchMedia('(prefers-color-scheme: dark)')
        let sprites = makeFlakes(document.documentElement.classList.contains('dark'))
        let width = 0
        let height = 0
        let raf = 0
        let last = 0
        let time = 0
        const flakes: Flake[] = []

        const create = (initial: boolean): Flake => {
            const near = Math.random() < 0.12
            return {
                x: random(0, width),
                y: initial ? random(0, height) : random(-22, -4),
                radius: near ? random(4, 8) : random(1.3, 3.8),
                speed: near ? random(24, 42) : random(9, 25),
                drift: random(5, 17),
                phase: random(0, Math.PI * 2),
                angle: random(0, Math.PI * 2),
                spin: random(-0.45, 0.45),
                opacity: near ? random(0.38, 0.65) : random(0.35, 0.8),
                sprite: Math.floor(random(0, 5)),
            }
        }

        const draw = () => {
            ctx.clearRect(0, 0, width, height)
            for (const flake of flakes) {
                ctx.globalAlpha = flake.opacity
                const size = flake.radius * 2
                ctx.save()
                ctx.translate(flake.x, flake.y)
                ctx.rotate(flake.angle)
                ctx.drawImage(sprites[flake.sprite], -flake.radius, -flake.radius, size, size)
                ctx.restore()
            }
            ctx.globalAlpha = 1
        }

        const resize = () => {
            const w = canvas.clientWidth
            const h = canvas.clientHeight
            if (!w || !h) return
            const oldWidth = width
            const oldHeight = height
            width = w
            height = h
            const dpr = Math.min(window.devicePixelRatio || 1, 1.5)
            canvas.width = Math.round(w * dpr)
            canvas.height = Math.round(h * dpr)
            ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
            if (oldWidth && oldHeight) {
                for (const flake of flakes) {
                    flake.x *= width / oldWidth
                    flake.y *= height / oldHeight
                }
            }
            const count = Math.min(115, Math.max(22, Math.round(width * height / 14500)))
            if (flakes.length > count) flakes.length = count
            while (flakes.length < count) flakes.push(create(true))
            draw()
        }

        const frame = (timestamp: number) => {
            if (timestamp - last >= FRAME_INTERVAL) {
                const dt = last ? Math.min((timestamp - last) / 1000, 0.1) : 0
                last = timestamp
                time += dt
                const gust = Math.sin(time * 0.37) * 7 + Math.sin(time * 0.13) * 5
                for (const flake of flakes) {
                    flake.y += flake.speed * dt
                    flake.x += (gust + Math.sin(time * 0.9 + flake.phase) * flake.drift) * dt
                    flake.angle += flake.spin * dt
                    if (flake.x < -12) flake.x = width + 10
                    if (flake.x > width + 12) flake.x = -10
                    if (flake.y > height + 12) Object.assign(flake, create(false))
                }
                draw()
            }
            raf = requestAnimationFrame(frame)
        }
        const stop = () => {
            cancelAnimationFrame(raf)
            raf = 0
            last = 0
        }
        const start = () => {
            if (!raf && !document.hidden && !motion.matches) raf = requestAnimationFrame(frame)
        }
        const syncMotion = () => {
            stop()
            draw()
            start()
        }
        const onVisibility = () => document.hidden ? stop() : start()
        const refreshColors = () => {
            sprites = makeFlakes(document.documentElement.classList.contains('dark'))
            draw()
        }
        const observer = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(resize) : null
        const themeObserver = new MutationObserver(refreshColors)
        themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] })
        observer?.observe(canvas)
        window.addEventListener('resize', resize)
        document.addEventListener('visibilitychange', onVisibility)
        motion.addEventListener('change', syncMotion)
        scheme.addEventListener('change', refreshColors)
        resize()
        start()
        return () => {
            stop()
            observer?.disconnect()
            themeObserver.disconnect()
            window.removeEventListener('resize', resize)
            document.removeEventListener('visibilitychange', onVisibility)
            motion.removeEventListener('change', syncMotion)
            scheme.removeEventListener('change', refreshColors)
        }
    }, [])

    return (
        <div className={`christmas-decor christmas-decor--${variant}`} aria-hidden="true">
            <canvas ref={canvasRef} className="christmas-snowfall" />
            <div className="christmas-snowbank" />
        </div>
    )
}
